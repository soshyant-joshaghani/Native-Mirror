package app.nativemirror.shell;

import android.net.Uri;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebView;
import android.webkit.WebViewClient;

/**
 * Decides what happens to every navigation: stay in the app, or leave for the OS.
 *
 * <p>Without this a mirror is a bad app — {@code tel:} links do nothing, a link to another
 * site traps the user inside a frame with no address bar and no way back, and a failed
 * load shows a blank window.
 */
final class MirrorWebViewClient extends WebViewClient {

    private final MirrorActivity activity;

    MirrorWebViewClient(MirrorActivity activity) {
        this.activity = activity;
    }

    @Override
    public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
        final Uri uri = request.getUrl();
        if (MirrorConfig.isInternal(activity, uri)) {
            return false;
        }
        // Everything else — another site, tel:, mailto:, sms:, intent:, a store link —
        // belongs to whatever app the user has for it.
        activity.openOutside(uri.toString());
        return true;
    }

    @Override
    public void onPageStarted(WebView view, String url, android.graphics.Bitmap favicon) {
        activity.pageStarted();
    }

    @Override
    public void onPageFinished(WebView view, String url) {
        activity.setLoadProgress(100);
    }

    @Override
    public void onReceivedError(WebView view, WebResourceRequest request,
                                WebResourceError error) {
        // Only the page itself. A failed tracking pixel or a missing font is not a reason
        // to replace a perfectly good page with an error screen.
        if (request.isForMainFrame() && !activity.isShowingOffline()) {
            activity.showOffline();
        }
    }
}
