/*
 * native-mirror — the secure channel of the macOS and iOS clients, as their window code drives it.
 *
 * The page sends JSON texts with window.webkit.messageHandlers.nativeMirror.postMessage(text) and hears answers
 * and events through window.__nativeMirror.receive(text), which it defines. Only the main frame, while it shows
 * the build's exact origin, is listened to (WKScriptMessage.frameInfo says which frame wrote), and answers go to
 * the main frame only.
 *
 * STATUS: untested — written against the documented WebKit API, never compiled.
 */

#import <WebKit/WebKit.h>

@interface MirrorChannel : NSObject <WKScriptMessageHandler>

/* Before the web view exists: registers the handler on its configuration, then the build's extensions. */
- (instancetype)initWithConfiguration:(WKWebViewConfiguration *)configuration;

/* The web view, once it exists. */
@property(nonatomic, weak) WKWebView *web;

/* A new document committed: answers still owed to the old one are dropped. */
- (void)documentChanged;

@end

/* YES when `url`, or a frame's security origin, is on the build's exact origin: scheme, host and port. */
BOOL MirrorIsBuildOrigin(NSURL *url);
BOOL MirrorIsBuildSecurityOrigin(WKSecurityOrigin *origin);
