package app.nativemirror.shell;

import android.webkit.JavascriptInterface;

/**
 * The only thing the page can call in the app, exposed as {@code window.MirrorBridge}.
 *
 * <p>It is deliberately almost empty. A JavaScript interface is reachable from every page
 * the webview loads, so each method here has to be harmless even if the site is
 * compromised: {@code retry()} navigates to the one URL this app was built for, and
 * {@code pushToken()} returns a token whose whole purpose is to be sent to that site's
 * own server.
 *
 * <p>Anything that touched files, contacts or the clipboard would belong behind a real
 * origin check, and a mirror has no business needing it.
 */
public final class MirrorBridge {

    static final String NAME = "MirrorBridge";

    private final MirrorActivity activity;

    MirrorBridge(MirrorActivity activity) {
        this.activity = activity;
    }

    /** The offline page's "Try again" button. */
    @JavascriptInterface
    public void retry() {
        activity.reload();
    }

    /**
     * The FCM registration token, for a page that wants to register this install for
     * push. Empty when the app was not built with {@code "push": true}, or before
     * Firebase has issued one.
     */
    @JavascriptInterface
    public String pushToken() {
        return MirrorPush.token();
    }

    /** So a page can tell it is running inside the app rather than in a browser tab. */
    @JavascriptInterface
    public String platform() {
        return "android";
    }
}
