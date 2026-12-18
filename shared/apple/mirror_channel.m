/*
 * native-mirror — the secure channel of the macOS and iOS clients (CONTRACT.md of the installer kit, section 1).
 *
 * A message over 64 KiB is dropped unread, at most 30 requests a second are served and the rest answered
 * "busy", "hello" is answered here, and every other op goes to the extension that registered it.
 *
 * STATUS: untested — written against the documented WebKit API, never compiled.
 */

#import "mirror_channel.h"
#import "mirror_extension.h"

#include <sys/utsname.h>

#include "mirror_config.h"

/* Written by ctrl for each build: calls the "register" function of every extension compiled in, or nothing. */
void MirrorRegisterExtensions(void);

NSString *const MirrorErrorBadRequest = @"bad_request";
NSString *const MirrorErrorUnknownOp = @"unknown_op";
NSString *const MirrorErrorBusy = @"busy";
NSString *const MirrorErrorDenied = @"denied";
NSString *const MirrorErrorUnavailable = @"unavailable";
NSString *const MirrorErrorFailed = @"failed";
NSString *const MirrorErrorUpdateRequired = @"update_required";

static const NSUInteger kMaxMessageBytes = 64 * 1024;
static const int kMaxPerSecond = 30;
static const long long kMaxId = 1LL << 31;

static NSMutableDictionary<NSString *, MirrorOpHandler> *gOps;
static NSMutableSet<NSString *> *gAbilities;
static NSDictionary *gConfig;
static MirrorChannel *gChannel;

static BOOL ValidOp(NSString *op) {
    if (op.length == 0 || op.length > 48) {
        return NO;
    }
    for (NSUInteger i = 0; i < op.length; i++) {
        const unichar ch = [op characterAtIndex:i];
        if (!((ch >= 'a' && ch <= 'z') || ch == '_' || ch == '.')) {
            return NO;
        }
    }
    return YES;
}

static NSInteger PortOf(NSString *scheme, NSNumber *port) {
    if (port != nil && port.integerValue > 0) {
        return port.integerValue;
    }
    return [scheme isEqualToString:@"http"] ? 80 : 443;
}

BOOL MirrorIsBuildOrigin(NSURL *url) {
    static NSURL *own;
    static dispatch_once_t once;
    dispatch_once(&once, ^{
        own = [NSURL URLWithString:@MIRROR_ORIGIN];
    });
    if (url == nil || url.host == nil) {
        return NO;
    }
    NSString *scheme = url.scheme.lowercaseString;
    return [scheme isEqualToString:own.scheme.lowercaseString]
           && [url.host.lowercaseString isEqualToString:own.host.lowercaseString]
           && PortOf(scheme, url.port) == PortOf(scheme, own.port);
}

BOOL MirrorIsBuildSecurityOrigin(WKSecurityOrigin *origin) {
    NSString *scheme = origin.protocol.lowercaseString;
    NSURL *own = [NSURL URLWithString:@MIRROR_ORIGIN];
    return [scheme isEqualToString:own.scheme.lowercaseString]
           && [origin.host.lowercaseString isEqualToString:own.host.lowercaseString]
           && PortOf(scheme, origin.port > 0 ? @(origin.port) : nil) == PortOf(scheme, own.port);
}

/* --- the channel object ---------------------------------------------------------------------------------- */

@interface MirrorChannel ()
@property(nonatomic, assign) unsigned long long generation;
- (void)send:(NSDictionary *)envelope generation:(unsigned long long)generation;
@end

@interface MirrorReply ()
@property(nonatomic, strong) NSNumber *requestId;
@property(nonatomic, assign) unsigned long long generation;
@property(atomic, assign) BOOL answered;
@end

@implementation MirrorReply

- (BOOL)claim {
    @synchronized(self) {
        if (self.answered) {
            return NO;
        }
        self.answered = YES;
        return YES;
    }
}

- (void)ok:(id)data {
    if (![self claim]) {
        return;
    }
    NSDictionary *envelope = @{ @"id": self.requestId, @"ok": @YES, @"data": data ?: @{} };
    const unsigned long long generation = self.generation;
    dispatch_async(dispatch_get_main_queue(), ^{
        [gChannel send:envelope generation:generation];
    });
}

- (void)fail:(NSString *)code message:(NSString *)message {
    if (![self claim]) {
        return;
    }
    NSDictionary *envelope = @{
        @"id": self.requestId,
        @"ok": @NO,
        @"error": @{ @"code": code, @"message": message ?: @"" },
    };
    const unsigned long long generation = self.generation;
    dispatch_async(dispatch_get_main_queue(), ^{
        [gChannel send:envelope generation:generation];
    });
}

@end

@implementation MirrorChannel {
    NSTimeInterval _served[kMaxPerSecond];
    int _nextServed;
}

- (instancetype)initWithConfiguration:(WKWebViewConfiguration *)configuration {
    self = [super init];
    if (self != nil) {
        gChannel = self;
        _generation = 1;
        gOps = [NSMutableDictionary dictionary];
        gAbilities = [NSMutableSet set];
        NSData *config = [@MIRROR_EXTENSION_CONFIG dataUsingEncoding:NSUTF8StringEncoding];
        id parsed = [NSJSONSerialization JSONObjectWithData:config options:0 error:nil];
        gConfig = [parsed isKindOfClass:[NSDictionary class]] ? parsed : @{};
        [configuration.userContentController addScriptMessageHandler:self name:@"nativeMirror"];
        MirrorRegisterExtensions();
    }
    return self;
}

- (void)documentChanged {
    self.generation += 1;
}

/* At most kMaxPerSecond requests in any second. */
- (BOOL)admit {
    const NSTimeInterval now = [NSProcessInfo processInfo].systemUptime;
    if (_served[_nextServed] != 0 && now - _served[_nextServed] < 1.0) {
        return NO;
    }
    _served[_nextServed] = now;
    _nextServed = (_nextServed + 1) % kMaxPerSecond;
    return YES;
}

- (void)userContentController:(WKUserContentController *)controller
      didReceiveScriptMessage:(WKScriptMessage *)message {
    /* The main frame only, and only while it shows the build's exact origin. */
    if (!message.frameInfo.isMainFrame || !MirrorIsBuildSecurityOrigin(message.frameInfo.securityOrigin)) {
        return;
    }
    if (![message.body isKindOfClass:[NSString class]]) {
        return;
    }
    NSData *bytes = [(NSString *)message.body dataUsingEncoding:NSUTF8StringEncoding];
    if (bytes == nil || bytes.length > kMaxMessageBytes) {
        return;
    }
    id parsed = [NSJSONSerialization JSONObjectWithData:bytes options:0 error:nil];
    if (![parsed isKindOfClass:[NSDictionary class]]) {
        return;
    }
    NSDictionary *request = parsed;

    /* Without a usable id there is nothing to answer to. */
    id rawId = request[@"id"];
    if (![rawId isKindOfClass:[NSNumber class]] || CFGetTypeID((__bridge CFTypeRef)rawId) == CFBooleanGetTypeID()
        || strcmp([rawId objCType], @encode(double)) == 0 || strcmp([rawId objCType], @encode(float)) == 0) {
        return;
    }
    const long long id = [rawId longLongValue];
    if (id < 1 || id > kMaxId) {
        return;
    }
    MirrorReply *reply = [[MirrorReply alloc] init];
    reply.requestId = @(id);
    reply.generation = self.generation;
    if (![self admit]) {
        [reply fail:MirrorErrorBusy message:@"too many requests"];
        return;
    }

    for (NSString *key in request) {
        if (![key isEqualToString:@"id"] && ![key isEqualToString:@"op"] && ![key isEqualToString:@"args"]) {
            [reply fail:MirrorErrorBadRequest message:[@"unknown field " stringByAppendingString:key]];
            return;
        }
    }
    id op = request[@"op"];
    if (![op isKindOfClass:[NSString class]] || !ValidOp(op)) {
        [reply fail:MirrorErrorBadRequest message:@"op is [a-z_.]{1,48}"];
        return;
    }
    id args = request[@"args"] ?: @{};
    if (![args isKindOfClass:[NSDictionary class]]) {
        [reply fail:MirrorErrorBadRequest message:@"args is an object"];
        return;
    }
    if ([op isEqualToString:@"hello"]) {
        [reply ok:[self hello]];
        return;
    }
    MirrorOpHandler handler = gOps[op];
    if (handler == nil) {
        [reply fail:MirrorErrorUnknownOp message:[@"no op " stringByAppendingString:op]];
        return;
    }
    handler(args, reply);
}

- (NSDictionary *)hello {
    NSMutableArray *abis = [NSMutableArray array];
#if TARGET_OS_IPHONE
    [abis addObject:@"arm64"];
#else
    struct utsname machine;
    if (uname(&machine) == 0) {
        [abis addObject:[NSString stringWithUTF8String:machine.machine]];
    }
#endif
    return @{
        @"kit": @MIRROR_KIT_VERSION,
        @"protocol": @1,
        @"app": @MIRROR_VERSION,
        @"build": @(MIRROR_VERSION_CODE),
        @"store": @MIRROR_STORE,
        @"platform": @MIRROR_PLATFORM,
        @"abilities": [gAbilities.allObjects sortedArrayUsingSelector:@selector(compare:)],
        @"abis": abis,
    };
}

/* Main thread. `generation` 0 means "whatever document is there now" (events). */
- (void)send:(NSDictionary *)envelope generation:(unsigned long long)generation {
    WKWebView *web = self.web;
    if (web == nil || (generation != 0 && generation != self.generation) || !MirrorIsBuildOrigin(web.URL)) {
        return;
    }
    NSData *json = [NSJSONSerialization dataWithJSONObject:envelope options:0 error:nil];
    NSString *text = json ? [[NSString alloc] initWithData:json encoding:NSUTF8StringEncoding] : nil;
    if (text == nil) {
        return;
    }
    /* The text as a JavaScript string literal: JSON-quoted, with the two line separators JSON leaves raw. */
    NSData *quoted = [NSJSONSerialization dataWithJSONObject:text options:NSJSONWritingFragmentsAllowed error:nil];
    NSString *literal = [[NSString alloc] initWithData:quoted encoding:NSUTF8StringEncoding];
    literal = [[literal stringByReplacingOccurrencesOfString:@" " withString:@"\\u2028"]
        stringByReplacingOccurrencesOfString:@" " withString:@"\\u2029"];
    NSString *script =
        [NSString stringWithFormat:@"window.__nativeMirror && window.__nativeMirror.receive(%@)", literal];
    [web evaluateJavaScript:script completionHandler:nil];
}

@end

/* --- what extensions see ------------------------------------------------------------------------------- */

void MirrorRegisterOp(NSString *op, MirrorOpHandler handler) {
    if (!ValidOp(op) || [op isEqualToString:@"hello"] || gOps[op] != nil) {
        [NSException raise:NSInvalidArgumentException format:@"op %@ is taken or not [a-z_.]{1,48}", op];
    }
    gOps[op] = [handler copy];
}

void MirrorRegisterAbility(NSString *ability) {
    [gAbilities addObject:ability];
}

void MirrorEmit(NSString *event, NSDictionary *data) {
    NSDictionary *envelope = @{ @"event": event, @"data": data ?: @{} };
    dispatch_async(dispatch_get_main_queue(), ^{
        [gChannel send:envelope generation:0];
    });
}

NSDictionary *MirrorExtensionConfig(NSString *field) {
    id block = gConfig[field];
    return [block isKindOfClass:[NSDictionary class]] ? block : nil;
}

NSString *MirrorStore(void) {
    return @MIRROR_STORE;
}

BOOL MirrorDevBuild(void) {
    return MIRROR_DEV_BUILD ? YES : NO;
}
