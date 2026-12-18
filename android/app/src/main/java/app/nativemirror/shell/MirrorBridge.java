package app.nativemirror.shell;

import android.webkit.JavascriptInterface;

/**
 * The only thing the page can call in the app, exposed as {@code window.MirrorBridge}.
 *
 * <p>It is deliberately almost empty. A JavaScript interface is reachable from every page
 * and every frame the webview loads, and Android does not say which one called, so each
 * method here has to be harmless even if the site is compromised: {@code retry()}
 * navigates to the one URL this app was built for, {@code pushToken()} returns a token
 * whose whole purpose is to be sent to that site's own server, and {@code connect()} only
 * asks the shell to offer a port of the secure channel to the main frame, at the build's
 * exact origin, where no frame and no other site can receive it.
 *
 * <p>Everything else goes over that channel ({@link MirrorChannel}), never through here.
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

    /**
     * Asks for a port of the secure channel. The answer is a {@code message} event on the main window whose
     * data is {@code native-mirror:port} and whose {@code ports[0]} is the port, delivered only to the main frame
     * and only while it shows the build's origin. Each call offers a fresh port; the page keeps the newest.
     */
    @JavascriptInterface
    public void connect() {
        activity.connectChannel();
    }

    /** So a page can tell it is running inside the app rather than in a browser tab. */
    @JavascriptInterface
    public String platform() {
        return "android";
    }
}
