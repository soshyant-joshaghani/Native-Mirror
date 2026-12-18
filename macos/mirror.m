/*
 * native-mirror — macOS client.
 *
 * An NSWindow holding one WKWebView. AppKit and WebKit are both part of the OS, so the
 * .app bundle contains nothing but this binary, an Info.plist and an icon.
 *
 * Objective-C rather than Swift so clang can build it straight into a bundle: no Xcode
 * project, no SwiftPM manifest, no toolchain pinning.
 *
 * Everything app-specific arrives through .generated/mirror_config.h, which ctrl renders
 * before calling the compiler. The secure channel to the page, and the extensions a build may
 * carry, are in shared/apple/mirror_channel.m.
 *
 * STATUS: untested. Written against the documented AppKit and WebKit APIs but never
 * compiled — this project is developed on Windows. If it builds and runs, move macos to
 * "ready" in __ctrl__/platforms.json.
 */

#import <Cocoa/Cocoa.h>
#import <WebKit/WebKit.h>

#import "mirror_channel.h"
#include "mirror_config.h"

static NSString *const kScriptHandler = @"mirror";

static NSColor *MirrorColor(unsigned rgb) {
    return [NSColor colorWithSRGBRed:((rgb >> 16) & 0xFF) / 255.0
                               green:((rgb >> 8) & 0xFF) / 255.0
                                blue:(rgb & 0xFF) / 255.0
                               alpha:1.0];
}

/* `light` or `dark`, following the system's appearance as it changes. */
static NSColor *MirrorDynamic(unsigned light, unsigned dark) {
    return [NSColor colorWithName:nil dynamicProvider:^NSColor *(NSAppearance *appearance) {
        NSAppearanceName match = [appearance
            bestMatchFromAppearancesWithNames:@[ NSAppearanceNameAqua, NSAppearanceNameDarkAqua ]];
        return MirrorColor([match isEqualToString:NSAppearanceNameDarkAqua] ? dark : light);
    }];
}

/* ---------------------------------------------------------------------------------------
 * Host matching: the same rule as every other client — equal to the rule, or a subdomain.
 * ------------------------------------------------------------------------------------ */

static BOOL HostMatches(NSString *host, NSString *rule) {
    if (host.length == 0 || rule.length == 0) {
        return NO;
    }
    if ([host caseInsensitiveCompare:rule] == NSOrderedSame) {
        return YES;
    }
    NSString *suffix = [@"." stringByAppendingString:rule];
    return host.length > suffix.length
           && [host hasSuffix:[suffix lowercaseString]];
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
    [[NSWorkspace sharedWorkspace] openURL:url];
}

/* ------------------------------------------------------------------------------------ */

@interface MirrorDelegate : NSObject <NSApplicationDelegate,
                                      WKNavigationDelegate,
                                      WKUIDelegate,
                                      WKScriptMessageHandler>
@property(nonatomic, strong) NSWindow *window;
@property(nonatomic, strong) WKWebView *web;
@property(nonatomic, strong) MirrorChannel *channel;
@property(nonatomic, assign) BOOL showingOffline;
@end

@implementation MirrorDelegate

- (void)applicationDidFinishLaunching:(NSNotification *)notification {
    [self buildMenu];

    NSRect frame = NSMakeRect(0, 0, MIRROR_WINDOW_WIDTH, MIRROR_WINDOW_HEIGHT);
    self.window = [[NSWindow alloc]
        initWithContentRect:frame
                  styleMask:(NSWindowStyleMaskTitled | NSWindowStyleMaskClosable |
                             NSWindowStyleMaskMiniaturizable | NSWindowStyleMaskResizable)
                    backing:NSBackingStoreBuffered
                      defer:NO];
    self.window.title = @MIRROR_APP_NAME;
    self.window.contentMinSize = NSMakeSize(MIRROR_WINDOW_MIN_WIDTH, MIRROR_WINDOW_MIN_HEIGHT);
    /* The title bar shows the window's colour: the surface colour, light or dark with the system. */
    self.window.titlebarAppearsTransparent = YES;
    self.window.backgroundColor = MirrorDynamic(MIRROR_LIGHT_SURFACE, MIRROR_DARK_SURFACE);
#if MIRROR_REMEMBER_WINDOW
    /* AppKit remembers the frame for us, keyed by this name. */
    [self.window setFrameAutosaveName:@"MirrorWindow"];
#endif

    WKWebViewConfiguration *configuration = [[WKWebViewConfiguration alloc] init];
    /* The default data store is the persistent one: cookies, storage and service workers
       all survive a restart, which is what makes a mirror worth installing. */
    configuration.websiteDataStore = [WKWebsiteDataStore defaultDataStore];
    configuration.userContentController = [[WKUserContentController alloc] init];
    [configuration.userContentController addScriptMessageHandler:self name:kScriptHandler];
    self.channel = [[MirrorChannel alloc] initWithConfiguration:configuration];
    configuration.suppressesIncrementalRendering = NO;
#if MIRROR_HAS_USER_AGENT
    configuration.applicationNameForUserAgent = @MIRROR_USER_AGENT_SUFFIX;
#endif

    self.web = [[WKWebView alloc] initWithFrame:frame configuration:configuration];
    self.web.navigationDelegate = self;
    self.web.UIDelegate = self;
    self.channel.web = self.web;
    if (@available(macOS 12.0, *)) {
        self.web.underPageBackgroundColor =
            MirrorDynamic(MIRROR_LIGHT_BACKGROUND, MIRROR_DARK_BACKGROUND);
    }
    /* Two-finger swipe for back and forward, the gesture a Mac user expects. */
    self.web.allowsBackForwardNavigationGestures = YES;
    self.web.allowsMagnification = MIRROR_ZOOM ? YES : NO;
    self.web.autoresizingMask = NSViewWidthSizable | NSViewHeightSizable;
#if MIRROR_DEVTOOLS
    [self.web.configuration.preferences setValue:@YES forKey:@"developerExtrasEnabled"];
#endif

    self.window.contentView = self.web;
    [self.window makeKeyAndOrderFront:nil];
    [self navigate:[NSURL URLWithString:@MIRROR_URL]];
}

- (BOOL)applicationShouldTerminateAfterLastWindowClosed:(NSApplication *)application {
    return YES;
}

/* A {{scheme}}:// link, or an https link this app owns, opened from elsewhere. */
- (void)application:(NSApplication *)application openURLs:(NSArray<NSURL *> *)urls {
    for (NSURL *url in urls) {
        NSURL *resolved = [self resolveLaunchURL:url];
        if (resolved != nil) {
            [self.window makeKeyAndOrderFront:nil];
            [self navigate:resolved];
            return;
        }
    }
}

- (NSURL *)resolveLaunchURL:(NSURL *)url {
    if ([[url.scheme lowercaseString] isEqualToString:@MIRROR_SCHEME]) {
        NSString *path = url.resourceSpecifier ?: @"";
        while ([path hasPrefix:@"/"]) {
            path = [path substringFromIndex:1];
        }
        NSString *combined = [NSString stringWithFormat:@"%s/%@", MIRROR_ORIGIN, path];
        return [NSURL URLWithString:combined];
    }
    return IsInternal(url) ? url : nil;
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
    NSString *scheme = [url.scheme lowercaseString];

    if ([scheme isEqualToString:@"about"] || url == nil) {
        decide(WKNavigationActionPolicyAllow);
        return;
    }
    if (IsInternal(url)) {
        decide(WKNavigationActionPolicyAllow);
        return;
    }
    /* Another site, mailto:, tel:: whatever the user has for it. */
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
    /* NSURLErrorCancelled is the handler above doing its job. */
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

/* target=_blank. WKWebView opens nothing unless the app says what to do. */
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

/* The offline page's Try again button. */
- (void)userContentController:(WKUserContentController *)controller
      didReceiveScriptMessage:(WKScriptMessage *)message {
    if (self.showingOffline && [message.body isKindOfClass:[NSString class]] &&
        [(NSString *)message.body isEqualToString:@"retry"]) {
        [self navigate:[NSURL URLWithString:@MIRROR_URL]];
    }
}

/* --- the things WKWebView leaves to the app ---------------------------------------- */

/* Without this, <input type="file"> does nothing at all on macOS. */
- (void)webView:(WKWebView *)webView
    runOpenPanelWithParameters:(WKOpenPanelParameters *)parameters
              initiatedByFrame:(WKFrameInfo *)frame
             completionHandler:(void (^)(NSArray<NSURL *> *))complete {
    NSOpenPanel *panel = [NSOpenPanel openPanel];
    panel.allowsMultipleSelection = parameters.allowsMultipleSelection;
    panel.canChooseDirectories = parameters.allowsDirectories;
    panel.canChooseFiles = YES;
    [panel beginSheetModalForWindow:self.window
                 completionHandler:^(NSModalResponse response) {
                     complete(response == NSModalResponseOK ? panel.URLs : nil);
                 }];
}

/* Likewise alert(), confirm() and prompt(): ignored unless the app shows them. */
- (void)webView:(WKWebView *)webView
    runJavaScriptAlertPanelWithMessage:(NSString *)message
                      initiatedByFrame:(WKFrameInfo *)frame
                     completionHandler:(void (^)(void))complete {
    NSAlert *alert = [[NSAlert alloc] init];
    alert.messageText = @MIRROR_APP_NAME;
    alert.informativeText = message;
    [alert addButtonWithTitle:@"OK"];
    [alert beginSheetModalForWindow:self.window
                 completionHandler:^(NSModalResponse response) {
                     complete();
                 }];
}

- (void)webView:(WKWebView *)webView
    runJavaScriptConfirmPanelWithMessage:(NSString *)message
                        initiatedByFrame:(WKFrameInfo *)frame
                       completionHandler:(void (^)(BOOL))complete {
    NSAlert *alert = [[NSAlert alloc] init];
    alert.messageText = @MIRROR_APP_NAME;
    alert.informativeText = message;
    [alert addButtonWithTitle:@"OK"];
    [alert addButtonWithTitle:@"Cancel"];
    [alert beginSheetModalForWindow:self.window
                 completionHandler:^(NSModalResponse response) {
                     complete(response == NSAlertFirstButtonReturn);
                 }];
}

- (void)webView:(WKWebView *)webView
    requestMediaCapturePermissionForOrigin:(WKSecurityOrigin *)origin
                          initiatedByFrame:(WKFrameInfo *)frame
                                      type:(WKMediaCaptureType)type
                           decisionHandler:
                               (void (^)(WKPermissionDecision))decide {
    /* Prompt, for the build's exact origin only; a frame from elsewhere is refused. macOS then
       shows its own camera/microphone sheet the first time, using the usage strings in Info.plist. */
    decide(MirrorIsBuildSecurityOrigin(origin) ? WKPermissionDecisionPrompt
                                               : WKPermissionDecisionDeny);
}

/* --- the menu bar ------------------------------------------------------------------- */

/*
 * A Mac app with no menu has no Cmd+Q, no Cmd+C and no Cmd+W. This is the smallest menu
 * that makes the window behave like an application rather than a kiosk.
 */
- (void)buildMenu {
    NSMenu *root = [[NSMenu alloc] init];

    NSMenuItem *appItem = [[NSMenuItem alloc] init];
    NSMenu *appMenu = [[NSMenu alloc] init];
    [appMenu addItemWithTitle:@"About " @MIRROR_APP_NAME
                       action:@selector(orderFrontStandardAboutPanel:)
                keyEquivalent:@""];
    [appMenu addItem:[NSMenuItem separatorItem]];
    [appMenu addItemWithTitle:@"Hide " @MIRROR_APP_NAME
                       action:@selector(hide:)
                keyEquivalent:@"h"];
    [appMenu addItemWithTitle:@"Quit " @MIRROR_APP_NAME
                       action:@selector(terminate:)
                keyEquivalent:@"q"];
    appItem.submenu = appMenu;
    [root addItem:appItem];

    NSMenuItem *editItem = [[NSMenuItem alloc] init];
    NSMenu *editMenu = [[NSMenu alloc] initWithTitle:@"Edit"];
    [editMenu addItemWithTitle:@"Undo" action:@selector(undo:) keyEquivalent:@"z"];
    [editMenu addItemWithTitle:@"Redo" action:@selector(redo:) keyEquivalent:@"Z"];
    [editMenu addItem:[NSMenuItem separatorItem]];
    [editMenu addItemWithTitle:@"Cut" action:@selector(cut:) keyEquivalent:@"x"];
    [editMenu addItemWithTitle:@"Copy" action:@selector(copy:) keyEquivalent:@"c"];
    [editMenu addItemWithTitle:@"Paste" action:@selector(paste:) keyEquivalent:@"v"];
    [editMenu addItemWithTitle:@"Select All"
                        action:@selector(selectAll:)
                 keyEquivalent:@"a"];
    editItem.submenu = editMenu;
    [root addItem:editItem];

    NSMenuItem *viewItem = [[NSMenuItem alloc] init];
    NSMenu *viewMenu = [[NSMenu alloc] initWithTitle:@"View"];
    [viewMenu addItemWithTitle:@"Reload" action:@selector(reload:) keyEquivalent:@"r"];
    [viewMenu addItemWithTitle:@"Back" action:@selector(goBack:) keyEquivalent:@"["];
    [viewMenu addItemWithTitle:@"Forward" action:@selector(goForward:) keyEquivalent:@"]"];
    [viewMenu addItem:[NSMenuItem separatorItem]];
    [viewMenu addItemWithTitle:@"Enter Full Screen"
                        action:@selector(toggleFullScreen:)
                 keyEquivalent:@"f"];
    viewItem.submenu = viewMenu;
    [root addItem:viewItem];

    NSApplication.sharedApplication.mainMenu = root;
}

/* The View menu's items act on the web view; routing them here keeps the menu generic. */
- (void)reload:(id)sender {
    if (self.showingOffline) {
        [self navigate:[NSURL URLWithString:@MIRROR_URL]];
    } else {
        [self.web reload];
    }
}

- (void)goBack:(id)sender {
    [self.web goBack];
}

- (void)goForward:(id)sender {
    [self.web goForward];
}

@end

int main(int argc, const char *argv[]) {
    @autoreleasepool {
        NSApplication *app = [NSApplication sharedApplication];
        [app setActivationPolicy:NSApplicationActivationPolicyRegular];
        MirrorDelegate *delegate = [[MirrorDelegate alloc] init];
        app.delegate = delegate;
        [app run];
    }
    return 0;
}
