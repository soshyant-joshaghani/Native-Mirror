package app.nativemirror.shell;

import android.Manifest;
import android.app.Activity;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.net.ConnectivityManager;
import android.net.NetworkCapabilities;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.view.WindowInsets;
import android.webkit.CookieManager;
import android.webkit.PermissionRequest;
import android.webkit.ValueCallback;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.widget.FrameLayout;

/**
 * The whole Android client: one Activity holding one WebView.
 *
 * <p>No AndroidX, no Compose, no fragments, no layout XML — the view tree is four lines
 * of Java because it is a webview and a progress line.
 *
 * <p>What is here is only what a webview cannot do for itself: routing links that leave
 * the site out to the browser, bridging OS permissions for the camera and location,
 * running the file picker for {@code <input type=file>}, showing something other than
 * a blank window when the network is gone, and the secure channel to the page
 * ({@link MirrorChannel}) with whatever extensions the build carries.
 */
public final class MirrorActivity extends Activity {

    private static final int REQUEST_FILE_CHOOSER = 1001;
    private static final int REQUEST_WEB_PERMISSION = 1002;
    private static final int REQUEST_GEOLOCATION = 1003;
    private static final int REQUEST_NOTIFICATIONS = 1004;

    private WebView web;
    private View progress;
    private MirrorChannel channel;

    /** Set while the file picker is open, cleared when it returns. */
    private ValueCallback<Uri[]> fileCallback;

    /** The page's camera/microphone request, held while the OS asks the user, and what of it may be granted. */
    private PermissionRequest pendingWebPermission;
    private String[] pendingWebResources;

    /** The page's geolocation request, held the same way. */
    private String pendingGeolocationOrigin;
    private android.webkit.GeolocationPermissions.Callback pendingGeolocationCallback;

    private String offlineHtml;
    private boolean showingOffline;

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);

        offlineHtml = MirrorConfig.offlineHtml(this);

        final FrameLayout root = new FrameLayout(this);
        root.setBackgroundColor(getColor(R.color.mirror_surface));
        keepBetweenSystemBars(root);

        web = new WebView(this);
        web.setLayoutParams(new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
        web.setBackgroundColor(getColor(R.color.mirror_background));
        root.addView(web);

        progress = new View(this);
        progress.setBackgroundColor(MirrorConfig.primaryColor(this));
        final int thickness = Math.round(TypedValue.applyDimension(
                TypedValue.COMPLEX_UNIT_DIP, 3f, getResources().getDisplayMetrics()));
        final FrameLayout.LayoutParams progressLayout =
                new FrameLayout.LayoutParams(0, thickness, Gravity.TOP);
        progress.setLayoutParams(progressLayout);
        progress.setVisibility(View.GONE);
        root.addView(progress);

        setContentView(root);

        configure(web);
        web.setWebViewClient(new MirrorWebViewClient(this));
        web.setWebChromeClient(new MirrorChromeClient(this));
        web.addJavascriptInterface(new MirrorBridge(this), MirrorBridge.NAME);
        web.setDownloadListener((url, agent, disposition, mime, length) -> openOutside(url));

        channel = new MirrorChannel(this, web, root);
        channel.attachExtensions();

        if (state != null) {
            // A configuration change we did not declare, or a process restart: put the
            // user back where they were rather than at the home page.
            web.restoreState(state);
            return;
        }

        askForNotificationsOnce();
        final String deepLink = MirrorConfig.navigationFor(this, getIntent().getData());
        load(deepLink != null ? deepLink : MirrorConfig.url(this));
    }

    /**
     * From Android 15 an app that targets it is drawn under the system bars and the bar colours are ignored: keep the
     * page between the bars (and above the keyboard), on a root painted the surface colour, which is what the bars
     * then show. Elsewhere the system lays the window out like that itself.
     */
    private void keepBetweenSystemBars(View root) {
        if (Build.VERSION.SDK_INT < 35 || getApplicationInfo().targetSdkVersion < 35) {
            return;
        }
        root.setOnApplyWindowInsetsListener((view, insets) -> {
            final android.graphics.Insets taken = insets.getInsets(
                    WindowInsets.Type.systemBars()
                            | WindowInsets.Type.displayCutout()
                            | WindowInsets.Type.ime());
            view.setPadding(taken.left, taken.top, taken.right, taken.bottom);
            return WindowInsets.CONSUMED;
        });
    }

    private void configure(WebView view) {
        final WebSettings settings = view.getSettings();

        settings.setJavaScriptEnabled(true);
        settings.setDomStorageEnabled(true);
        settings.setDatabaseEnabled(true);
        settings.setJavaScriptCanOpenWindowsAutomatically(true);
        // One window: window.open and target=_blank go through shouldOverrideUrlLoading,
        // which is where the internal/external decision already lives.
        settings.setSupportMultipleWindows(false);
        settings.setMediaPlaybackRequiresUserGesture(false);
        settings.setLoadWithOverviewMode(true);
        settings.setUseWideViewPort(true);
        settings.setCacheMode(WebSettings.LOAD_DEFAULT);
        // Mixed content stays blocked: a mirror should not be a way around HTTPS.
        settings.setMixedContentMode(WebSettings.MIXED_CONTENT_NEVER_ALLOW);
        settings.setGeolocationEnabled(true);
        // The page has no business reading the device's files or content providers.
        settings.setAllowFileAccess(false);
        settings.setAllowContentAccess(false);

        final boolean zoom = MirrorConfig.zoom(this);
        settings.setSupportZoom(zoom);
        settings.setBuiltInZoomControls(zoom);
        settings.setDisplayZoomControls(false);

        final String suffix = MirrorConfig.userAgentSuffix(this);
        if (suffix != null && !suffix.isEmpty()) {
            settings.setUserAgentString(settings.getUserAgentString() + " " + suffix);
        }

        final CookieManager cookies = CookieManager.getInstance();
        cookies.setAcceptCookie(true);
        // The site's own cookies only: an embedded frame from elsewhere gets none.
        cookies.setAcceptThirdPartyCookies(view, false);

        // Only a dev build: a release has no inspector (ctrl refuses one that asks).
        if (MirrorConfig.devtools(this)) {
            WebView.setWebContentsDebuggingEnabled(true);
        }
    }

    // --- navigation ----------------------------------------------------------------------

    void load(String url) {
        showingOffline = false;
        if (isOffline()) {
            // Saves the user a spinner that is going to fail anyway.
            showOffline();
            return;
        }
        web.loadUrl(url);
    }

    /** Called by the web view client when a main-frame navigation fails outright. */
    void showOffline() {
        showingOffline = true;
        setLoadProgress(100);
        web.loadDataWithBaseURL(null, offlineHtml, "text/html", "utf-8", null);
    }

    boolean isShowingOffline() {
        return showingOffline;
    }

    /** The offline page's Try again button, and the push bridge, both land here. */
    void reload() {
        runOnUiThread(() -> load(MirrorConfig.url(this)));
    }

    /** MirrorBridge.connect(), from the JavaScript thread. */
    void connectChannel() {
        runOnUiThread(() -> {
            if (channel != null) {
                channel.offer();
            }
        });
    }

    /** A main-frame navigation started: the ports belonged to the document that is leaving. */
    void pageStarted() {
        if (channel != null) {
            channel.closePorts();
        }
    }

    private boolean isOffline() {
        final ConnectivityManager manager = getSystemService(ConnectivityManager.class);
        if (manager == null) {
            return false;
        }
        final android.net.Network active = manager.getActiveNetwork();
        if (active == null) {
            return true;
        }
        final NetworkCapabilities capabilities = manager.getNetworkCapabilities(active);
        return capabilities == null
                || !capabilities.hasCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET);
    }

    /** Hands a URL the app does not own to whatever app the user has for it. */
    void openOutside(String url) {
        try {
            final Intent intent = new Intent(Intent.ACTION_VIEW, Uri.parse(url));
            intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
            startActivity(intent);
        } catch (RuntimeException ignored) {
            // No app for tel: on a tablet, no browser at all: better to do nothing than
            // to crash the mirror over a link.
        }
    }

    void setLoadProgress(int percent) {
        if (progress == null) {
            return;
        }
        if (percent >= 100) {
            progress.setVisibility(View.GONE);
            return;
        }
        progress.setVisibility(View.VISIBLE);
        final ViewGroup.LayoutParams params = progress.getLayoutParams();
        params.width = (int) ((long) web.getWidth() * percent / 100L);
        progress.setLayoutParams(params);
    }

    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        setIntent(intent);
        // singleTask: a deep link arrives here rather than in a second Activity.
        final String url = MirrorConfig.navigationFor(this, intent.getData());
        if (url != null) {
            load(url);
        }
    }

    @Override
    public void onBackPressed() {
        if (showingOffline) {
            super.onBackPressed();
        } else if (web.canGoBack()) {
            web.goBack();
        } else {
            super.onBackPressed();
        }
    }

    @Override
    protected void onSaveInstanceState(Bundle state) {
        super.onSaveInstanceState(state);
        web.saveState(state);
    }

    @Override
    protected void onPause() {
        web.onPause();
        web.pauseTimers();
        super.onPause();
    }

    @Override
    protected void onResume() {
        super.onResume();
        web.resumeTimers();
        web.onResume();
        channel.onResume();
    }

    @Override
    protected void onDestroy() {
        if (channel != null) {
            channel.onDestroy();
        }
        if (web != null) {
            web.destroy();
        }
        super.onDestroy();
    }

    // --- the file picker -----------------------------------------------------------------

    /** True when the picker was opened; the caller's callback is answered in onActivityResult. */
    boolean openFileChooser(ValueCallback<Uri[]> callback, Intent intent) {
        if (fileCallback != null) {
            fileCallback.onReceiveValue(null);
        }
        fileCallback = callback;
        try {
            startActivityForResult(intent, REQUEST_FILE_CHOOSER);
            return true;
        } catch (RuntimeException exception) {
            fileCallback = null;
            return false;
        }
    }

    @Override
    protected void onActivityResult(int request, int result, Intent data) {
        if (request != REQUEST_FILE_CHOOSER) {
            super.onActivityResult(request, result, data);
            return;
        }
        if (fileCallback == null) {
            return;
        }
        // parseResult handles the single-file, multiple-file and camera-capture cases.
        fileCallback.onReceiveValue(
                android.webkit.WebChromeClient.FileChooserParams.parseResult(result, data));
        fileCallback = null;
    }

    // --- permissions ---------------------------------------------------------------------

    private boolean granted(String permission) {
        return checkSelfPermission(permission) == PackageManager.PERMISSION_GRANTED;
    }

    /**
     * The page asked for the camera or the microphone. Only the build's own origin gets them, and only those
     * two: an embedded frame from elsewhere, or a request for anything else, is denied. The app has to hold the
     * matching OS permission before it can pass the grant on, so ask for it first if needed.
     */
    void requestWebPermission(PermissionRequest request) {
        if (!MirrorConfig.isBuildOrigin(this, request.getOrigin())) {
            request.deny();
            return;
        }
        final java.util.List<String> resources = new java.util.ArrayList<>();
        final java.util.List<String> needed = new java.util.ArrayList<>();
        for (String resource : request.getResources()) {
            if (PermissionRequest.RESOURCE_VIDEO_CAPTURE.equals(resource)) {
                resources.add(resource);
                if (!granted(Manifest.permission.CAMERA)) {
                    needed.add(Manifest.permission.CAMERA);
                }
            } else if (PermissionRequest.RESOURCE_AUDIO_CAPTURE.equals(resource)) {
                resources.add(resource);
                if (!granted(Manifest.permission.RECORD_AUDIO)) {
                    needed.add(Manifest.permission.RECORD_AUDIO);
                }
            }
        }
        if (resources.isEmpty()) {
            request.deny();
            return;
        }
        if (needed.isEmpty()) {
            request.grant(resources.toArray(new String[0]));
            return;
        }
        pendingWebPermission = request;
        pendingWebResources = resources.toArray(new String[0]);
        requestPermissions(needed.toArray(new String[0]), REQUEST_WEB_PERMISSION);
    }

    /** The page asked for the location: the build's own origin only. */
    void requestGeolocation(String origin,
                            android.webkit.GeolocationPermissions.Callback callback) {
        if (!MirrorConfig.isBuildOrigin(this, Uri.parse(origin))) {
            callback.invoke(origin, false, false);
            return;
        }
        if (granted(Manifest.permission.ACCESS_FINE_LOCATION)
                || granted(Manifest.permission.ACCESS_COARSE_LOCATION)) {
            callback.invoke(origin, true, false);
            return;
        }
        pendingGeolocationOrigin = origin;
        pendingGeolocationCallback = callback;
        requestPermissions(
                new String[]{
                        Manifest.permission.ACCESS_FINE_LOCATION,
                        Manifest.permission.ACCESS_COARSE_LOCATION,
                },
                REQUEST_GEOLOCATION);
    }

    private void askForNotificationsOnce() {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.TIRAMISU) {
            return;
        }
        if (!MirrorConfig.push(this) || granted(Manifest.permission.POST_NOTIFICATIONS)) {
            return;
        }
        requestPermissions(
                new String[]{Manifest.permission.POST_NOTIFICATIONS}, REQUEST_NOTIFICATIONS);
    }

    @Override
    public void onRequestPermissionsResult(int request, String[] permissions, int[] results) {
        boolean allowed = results.length > 0;
        for (int result : results) {
            allowed = allowed && result == PackageManager.PERMISSION_GRANTED;
        }

        if (request == REQUEST_WEB_PERMISSION && pendingWebPermission != null) {
            if (allowed) {
                pendingWebPermission.grant(pendingWebResources);
            } else {
                pendingWebPermission.deny();
            }
            pendingWebPermission = null;
            pendingWebResources = null;
            return;
        }

        if (request == REQUEST_GEOLOCATION && pendingGeolocationCallback != null) {
            // Either of the two location permissions is enough for the page.
            final boolean anyLocation =
                    granted(Manifest.permission.ACCESS_FINE_LOCATION)
                            || granted(Manifest.permission.ACCESS_COARSE_LOCATION);
            pendingGeolocationCallback.invoke(pendingGeolocationOrigin, anyLocation, false);
            pendingGeolocationCallback = null;
            pendingGeolocationOrigin = null;
            return;
        }

        super.onRequestPermissionsResult(request, permissions, results);
    }
}
