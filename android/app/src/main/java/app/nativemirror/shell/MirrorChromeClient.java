package app.nativemirror.shell;

import android.content.Intent;
import android.net.Uri;
import android.webkit.GeolocationPermissions;
import android.webkit.PermissionRequest;
import android.webkit.ValueCallback;
import android.webkit.WebChromeClient;
import android.webkit.WebView;

/**
 * The page's requests to the device: the file picker, the camera, the microphone, the
 * user's location, and how far the load has got.
 *
 * <p>Everything here is a callback a bare {@code WebView} leaves unimplemented, which is
 * why an uploaded file silently does nothing in a shell that skips this class.
 */
final class MirrorChromeClient extends WebChromeClient {

    private final MirrorActivity activity;

    MirrorChromeClient(MirrorActivity activity) {
        this.activity = activity;
    }

    @Override
    public boolean onShowFileChooser(WebView view, ValueCallback<Uri[]> callback,
                                     FileChooserParams params) {
        // createIntent honours accept="image/*", multiple, and capture from the markup.
        final Intent intent = params.createIntent();
        if (params.getMode() == FileChooserParams.MODE_OPEN_MULTIPLE) {
            intent.putExtra(Intent.EXTRA_ALLOW_MULTIPLE, true);
        }
        return activity.openFileChooser(callback, intent);
    }

    @Override
    public void onPermissionRequest(PermissionRequest request) {
        activity.requestWebPermission(request);
    }

    @Override
    public void onPermissionRequestCanceled(PermissionRequest request) {
        // The page gave up waiting; nothing to clean up beyond the OS dialog closing.
    }

    @Override
    public void onGeolocationPermissionsShowPrompt(String origin,
                                                   GeolocationPermissions.Callback callback) {
        activity.requestGeolocation(origin, callback);
    }

    @Override
    public void onProgressChanged(WebView view, int progress) {
        activity.setLoadProgress(progress);
    }
}
