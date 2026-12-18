/*
 * native-mirror — iOS client.
 *
 * A UIViewController holding one WKWebView, filling the screen. UIKit and WebKit are
 * both part of iOS, so the .app contains nothing but this binary, an Info.plist and the
 * icons.
 *
 * No Xcode project: clang compiles this directly and ctrl assembles the bundle, the same
 * way the macOS client is built.
 *
 * Everything app-specific arrives through .generated/mirror_config.h, which ctrl renders
 * before calling the compiler. The secure channel to the page, and the extensions a build may
 * carry, are in shared/apple/mirror_channel.m.
 *
 * STATUS: untested. Written against the documented UIKit and WebKit APIs but never
 * compiled — this project is developed on Windows. If it builds and runs, move ios to
 * "ready" in __ctrl__/platforms.json.
 */

#import <UIKit/UIKit.h>
#import <WebKit/WebKit.h>

#import "mirror_channel.h"
#include "mirror_config.h"

static NSString *const kScriptHandler = @"mirror";

static UIColor *MirrorColor(unsigned rgb) {
    return [UIColor colorWithRed:((rgb >> 16) & 0xFF) / 255.0
                           green:((rgb >> 8) & 0xFF) / 255.0
                            blue:(rgb & 0xFF) / 255.0
                           alpha:1.0];
}

/* `light` or `dark`, following the system's appearance as it changes. */
static UIColor *MirrorDynamic(unsigned light, unsigned dark) {
    return [UIColor colorWithDynamicProvider:^UIColor *(UITraitCollection *traits) {
        return MirrorColor(traits.userInterfaceStyle == UIUserInterfaceStyleDark ? dark : light);
    }];
}

/* ---------------------------------------------------------------------------------------
 * Host matching: the same rule as every other client.
 * ------------------------------------------------------------------------------------ */

static BOOL HostMatches(NSString *host, NSString *rule) {
    if (host.length == 0 || rule.length == 0) {
        return NO;
    }
    if ([host caseInsensitiveCompare:rule] == NSOrderedSame) {
        return YES;
    }
    NSString *suffix = [@"." stringByAppendingString:[rule lowercaseString]];
    return host.length > suffix.length && [host hasSuffix:suffix];
}

static NSArray<NSString *> *HostList(const char *const *items, size_t count) {
    NSMutableArray<NSString *> *out = [NSMutableArray arrayWithCapacity:count];
    for (size_t i = 0; i < count; i++) {
        NSString *value = [NSString stringWithUTF8String:items[i]];
        if (value.length > 0) {
            [out addObject:[value lowercaseString]];
        }
    }
    return out;
}

static BOOL IsInternal(NSURL *url) {
    if (url == nil) {
        return NO;
    }
    /* A release refuses cleartext: an http link, even to the site itself, goes to the browser. */
    NSString *scheme = [url.scheme lowercaseString];
    if (![scheme isEqualToString:@"https"] && !(MIRROR_DEV_BUILD && [scheme isEqualToString:@"http"])) {
        return NO;
    }
    NSString *host = [url.host lowercaseString];
    if (host.length == 0) {
        return NO;
    }

    static const char *const internalHosts[] = MIRROR_INTERNAL_HOSTS;
    static const char *const externalHosts[] = MIRROR_EXTERNAL_HOSTS;

    for (NSString *rule in HostList(externalHosts,
                                    sizeof(externalHosts) / sizeof(externalHosts[0]))) {
        if (HostMatches(host, rule)) {
            return NO;
        }
    }
    for (NSString *rule in HostList(internalHosts,
                                    sizeof(internalHosts) / sizeof(internalHosts[0]))) {
        if (HostMatches(host, rule)) {
            return YES;
        }
    }
    return NO;
}

static void OpenOutside(NSURL *url) {
    [[UIApplication sharedApplication] openURL:url options:@{} completionHandler:nil];
}

/* ------------------------------------------------------------------------------------ */

@interface MirrorController : UIViewController <WKNavigationDelegate,
                                                WKUIDelegate,
                                                WKScriptMessageHandler>
@property(nonatomic, strong) WKWebView *web;
@property(nonatomic, strong) MirrorChannel *channel;
@property(nonatomic, assign) BOOL showingOffline;
- (void)navigate:(NSURL *)url;
@end

@implementation MirrorController

- (void)viewDidLoad {
    [super viewDidLoad];

    /* What shows behind the status bar and wherever the page paints nothing. */
    self.view.backgroundColor = MirrorDynamic(MIRROR_LIGHT_SURFACE, MIRROR_DARK_SURFACE);

    WKWebViewConfiguration *configuration = [[WKWebViewConfiguration alloc] init];
    configuration.websiteDataStore = [WKWebsiteDataStore defaultDataStore];
    configuration.userContentController = [[WKUserContentController alloc] init];
    [configuration.userContentController addScriptMessageHandler:self name:kScriptHandler];
    self.channel = [[MirrorChannel alloc] initWithConfiguration:configuration];
    configuration.allowsInlineMediaPlayback = YES;
    configuration.mediaTypesRequiringUserActionForPlayback = WKAudiovisualMediaTypeNone;
#if MIRROR_HAS_USER_AGENT
    configuration.applicationNameForUserAgent = @MIRROR_USER_AGENT_SUFFIX;
#endif
#if MIRROR_PUSH
    /* The page reads window.mirrorPushToken and registers it with its own server. It is
       declared before any page script runs so nothing has to poll for it. */
    [configuration.userContentController
        addUserScript:[[WKUserScript alloc]
                          initWithSource:@"window.mirrorPushToken = window.mirrorPushToken || '';"
                           injectionTime:WKUserScriptInjectionTimeAtDocumentStart
                        forMainFrameOnly:NO]];
#endif

    self.web = [[WKWebView alloc] initWithFrame:self.view.bounds
                                  configuration:configuration];
    self.web.navigationDelegate = self;
    self.web.UIDelegate = self;
    self.channel.web = self.web;
    /* Edge swipe for back, the gesture an iOS user expects. */
    self.web.allowsBackForwardNavigationGestures = YES;
    self.web.autoresizingMask =
        UIViewAutoresizingFlexibleWidth | UIViewAutoresizingFlexibleHeight;
    self.web.scrollView.contentInsetAdjustmentBehavior =
        UIScrollViewContentInsetAdjustmentAlways;
    self.web.backgroundColor = MirrorDynamic(MIRROR_LIGHT_BACKGROUND, MIRROR_DARK_BACKGROUND);
    self.web.opaque = NO;
#if MIRROR_DEVTOOLS
    if (@available(iOS 16.4, *)) {
        self.web.inspectable = YES;
    }
#endif
    if (!MIRROR_ZOOM) {
        self.web.scrollView.pinchGestureRecognizer.enabled = NO;
    }

    [self.view addSubview:self.web];
    [self navigate:[NSURL URLWithString:@MIRROR_URL]];
}

- (UIStatusBarStyle)preferredStatusBarStyle {
    /* A dark surface needs light text over it, and the other way round. */
    const unsigned rgb = self.traitCollection.userInterfaceStyle == UIUserInterfaceStyleDark
                             ? MIRROR_DARK_SURFACE
                             : MIRROR_LIGHT_SURFACE;
    const double luminance = (0.299 * ((rgb >> 16) & 0xFF) + 0.587 * ((rgb >> 8) & 0xFF) +
                              0.114 * (rgb & 0xFF)) / 255.0;
    return luminance < 0.6 ? UIStatusBarStyleLightContent : UIStatusBarStyleDarkContent;
}

- (void)traitCollectionDidChange:(UITraitCollection *)previous {
    [super traitCollectionDidChange:previous];
    [self setNeedsStatusBarAppearanceUpdate];
}

- (BOOL)prefersStatusBarHidden {
    return MIRROR_FULLSCREEN ? YES : NO;
}

/* --- navigation ------------------------------------------------------------------- */

- (void)navigate:(NSURL *)url {
    self.showingOffline = NO;
    [self.web loadRequest:[NSURLRequest requestWithURL:url]];
}

- (void)showOffline {
    self.showingOffline = YES;
    [self.web loadHTMLString:@MIRROR_OFFLINE_HTML
                     baseURL:[NSURL URLWithString:@MIRROR_ORIGIN]];
}

- (void)webView:(WKWebView *)webView
    decidePolicyForNavigationAction:(WKNavigationAction *)action
                    decisionHandler:(void (^)(WKNavigationActionPolicy))decide {
    NSURL *url = action.request.URL;
    if (url == nil || [[url.scheme lowercaseString] isEqualToString:@"about"]) {
        decide(WKNavigationActionPolicyAllow);
        return;
    }
    if (IsInternal(url)) {
        decide(WKNavigationActionPolicyAllow);
        return;
    }
    decide(WKNavigationActionPolicyCancel);
    OpenOutside(url);
}

/* A new document: answers the channel still owes the old one are dropped. */
- (void)webView:(WKWebView *)webView didCommitNavigation:(WKNavigation *)navigation {
    [self.channel documentChanged];
}

- (void)webView:(WKWebView *)webView
    didFailProvisionalNavigation:(WKNavigation *)navigation
                       withError:(NSError *)error {
    if (error.code != NSURLErrorCancelled && !self.showingOffline) {
        [self showOffline];
    }
}

- (void)webView:(WKWebView *)webView
    didFailNavigation:(WKNavigation *)navigation
            withError:(NSError *)error {
    if (error.code != NSURLErrorCancelled && !self.showingOffline) {
        [self showOffline];
    }
}

- (WKWebView *)webView:(WKWebView *)webView
    createWebViewWithConfiguration:(WKWebViewConfiguration *)configuration
               forNavigationAction:(WKNavigationAction *)action
                    windowFeatures:(WKWindowFeatures *)features {
    NSURL *url = action.request.URL;
    if (url != nil) {
        if (IsInternal(url)) {
            [self navigate:url];
        } else {
            OpenOutside(url);
        }
    }
    return nil;
}

- (void)userContentController:(WKUserContentController *)controller
      didReceiveScriptMessage:(WKScriptMessage *)message {
    /* The offline page's Try again button. */
    if (self.showingOffline && [message.body isKindOfClass:[NSString class]] &&
        [(NSString *)message.body isEqualToString:@"retry"]) {
        [self navigate:[NSURL URLWithString:@MIRROR_URL]];
    }
}

/* --- the things WKWebView leaves to the app ---------------------------------------- */

- (void)webView:(WKWebView *)webView
    runJavaScriptAlertPanelWithMessage:(NSString *)message
                      initiatedByFrame:(WKFrameInfo *)frame
                     completionHandler:(void (^)(void))complete {
    UIAlertController *alert =
        [UIAlertController alertControllerWithTitle:@MIRROR_APP_NAME
                                            message:message
                                     preferredStyle:UIAlertControllerStyleAlert];
    [alert addAction:[UIAlertAction actionWithTitle:@"OK"
                                             style:UIAlertActionStyleDefault
                                           handler:^(UIAlertAction *action) {
                                               complete();
                                           }]];
    [self presentViewController:alert animated:YES completion:nil];
}

- (void)webView:(WKWebView *)webView
    runJavaScriptConfirmPanelWithMessage:(NSString *)message
                        initiatedByFrame:(WKFrameInfo *)frame
                       completionHandler:(void (^)(BOOL))complete {
    UIAlertController *alert =
        [UIAlertController alertControllerWithTitle:@MIRROR_APP_NAME
                                            message:message
                                     preferredStyle:UIAlertControllerStyleAlert];
    [alert addAction:[UIAlertAction actionWithTitle:@"OK"
                                             style:UIAlertActionStyleDefault
                                           handler:^(UIAlertAction *action) {
                                               complete(YES);
                                           }]];
    [alert addAction:[UIAlertAction actionWithTitle:@"Cancel"
                                             style:UIAlertActionStyleCancel
                                           handler:^(UIAlertAction *action) {
                                               complete(NO);
                                           }]];
    [self presentViewController:alert animated:YES completion:nil];
}

- (void)webView:(WKWebView *)webView
    requestMediaCapturePermissionForOrigin:(WKSecurityOrigin *)origin
                          initiatedByFrame:(WKFrameInfo *)frame
                                      type:(WKMediaCaptureType)type
                           decisionHandler:(void (^)(WKPermissionDecision))decide {
    /* The build's exact origin only; a frame from elsewhere is refused. iOS then shows its own
       prompt, using the usage strings in Info.plist. */
    decide(MirrorIsBuildSecurityOrigin(origin) ? WKPermissionDecisionPrompt
                                               : WKPermissionDecisionDeny);
}

@end

/* ------------------------------------------------------------------------------------ */

@interface MirrorAppDelegate : NSObject <UIApplicationDelegate>
@property(nonatomic, strong) UIWindow *window;
@property(nonatomic, strong) MirrorController *controller;
@end

@implementation MirrorAppDelegate

- (BOOL)application:(UIApplication *)application
    didFinishLaunchingWithOptions:(NSDictionary *)options {
    self.window = [[UIWindow alloc] initWithFrame:UIScreen.mainScreen.bounds];
    self.controller = [[MirrorController alloc] init];
    self.window.rootViewController = self.controller;
    [self.window makeKeyAndVisible];

#if MIRROR_PUSH
    /* APNs. The entitlement and the certificate are yours to add; without them this call
       simply fails and the app carries on without push. */
    [application registerForRemoteNotifications];
#endif
    return YES;
}

/* A {{scheme}}:// link, or a Universal Link this app owns. */
- (BOOL)application:(UIApplication *)application
            openURL:(NSURL *)url
            options:(NSDictionary<UIApplicationOpenURLOptionsKey, id> *)options {
    if ([[url.scheme lowercaseString] isEqualToString:@MIRROR_SCHEME]) {
        NSString *path = url.resourceSpecifier ?: @"";
        while ([path hasPrefix:@"/"]) {
            path = [path substringFromIndex:1];
        }
        NSString *combined = [NSString stringWithFormat:@"%s/%@", MIRROR_ORIGIN, path];
        [self.controller navigate:[NSURL URLWithString:combined]];
        return YES;
    }
    if (IsInternal(url)) {
        [self.controller navigate:url];
        return YES;
    }
    return NO;
}

- (BOOL)application:(UIApplication *)application
    continueUserActivity:(NSUserActivity *)activity
      restorationHandler:(void (^)(NSArray<id<UIUserActivityRestoring>> *))restore {
    NSURL *url = activity.webpageURL;
    if (url != nil && IsInternal(url)) {
        [self.controller navigate:url];
        return YES;
    }
    return NO;
}

#if MIRROR_PUSH
- (void)application:(UIApplication *)application
    didRegisterForRemoteNotificationsWithDeviceToken:(NSData *)token {
    const unsigned char *bytes = token.bytes;
    NSMutableString *hex = [NSMutableString stringWithCapacity:token.length * 2];
    for (NSUInteger i = 0; i < token.length; i++) {
        [hex appendFormat:@"%02x", bytes[i]];
    }
    /* Handed to the page rather than to a server of ours: the shell never phones home. */
    NSString *script =
        [NSString stringWithFormat:@"window.mirrorPushToken = '%@';", hex];
    [self.controller.web evaluateJavaScript:script completionHandler:nil];
}

- (void)application:(UIApplication *)application
    didFailToRegisterForRemoteNotificationsWithError:(NSError *)error {
    NSLog(@"native-mirror: APNs registration failed: %@", error.localizedDescription);
}
#endif

@end

int main(int argc, char *argv[]) {
    @autoreleasepool {
        return UIApplicationMain(argc, argv, nil,
                                 NSStringFromClass([MirrorAppDelegate class]));
    }
}
