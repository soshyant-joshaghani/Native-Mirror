package app.nativemirror.shell;

import android.content.Context;
import android.content.res.Resources;
import android.net.Uri;

/**
 * The app's configuration, read from the resources ctrl generates into
 * {@code .generated/res/values/mirror.xml}.
 *
 * <p>Keeping it in resources is what lets the Java stay the same for every app: only
 * {@code applicationId} and these values change from one mirror to the next.
 */
final class MirrorConfig {

    private MirrorConfig() {
    }

    static String url(Context context) {
        return context.getString(R.string.mirror_url);
    }

    static String origin(Context context) {
        return context.getString(R.string.mirror_origin);
    }

    static String host(Context context) {
        return context.getString(R.string.mirror_host);
    }

    static String scheme(Context context) {
        return context.getString(R.string.mirror_scheme);
    }

    static String userAgentSuffix(Context context) {
        return context.getString(R.string.mirror_user_agent_suffix);
    }

    static String[] internalHosts(Context context) {
        return context.getResources().getStringArray(R.array.mirror_internal_hosts);
    }

    static String[] externalHosts(Context context) {
        return context.getResources().getStringArray(R.array.mirror_external_hosts);
    }

    static boolean zoom(Context context) {
        return context.getResources().getBoolean(R.bool.mirror_zoom);
    }

    static boolean devtools(Context context) {
        return context.getResources().getBoolean(R.bool.mirror_devtools);
    }

    static boolean push(Context context) {
        return context.getResources().getBoolean(R.bool.mirror_push);
    }

    static int primaryColor(Context context) {
        return context.getColor(R.color.mirror_primary);
    }

    static String kitVersion(Context context) {
        return context.getString(R.string.mirror_kit_version);
    }

    /** The stores.json id this build was made for, or {@code direct}. */
    static String store(Context context) {
        return context.getString(R.string.mirror_store);
    }

    /** A {@code dev} build; every release says false. */
    static boolean devBuild(Context context) {
        return context.getResources().getBoolean(R.bool.mirror_dev);
    }

    /**
     * True when {@code uri} is on the exact origin this build was made for: the same scheme, host and port.
     * The channel, the camera, the microphone and the location are for that origin only.
     */
    static boolean isBuildOrigin(Context context, Uri uri) {
        if (uri == null) {
            return false;
        }
        final Uri own = Uri.parse(origin(context));
        return own.getScheme() != null && own.getScheme().equalsIgnoreCase(uri.getScheme())
                && own.getHost() != null && own.getHost().equalsIgnoreCase(uri.getHost())
                && port(own) == port(uri);
    }

    private static int port(Uri uri) {
        if (uri.getPort() != -1) {
            return uri.getPort();
        }
        return "http".equalsIgnoreCase(uri.getScheme()) ? 80 : 443;
    }

    /** The app.json blocks the compiled-in extensions read, from the generated extensions.json asset. */
    static org.json.JSONObject extensionConfig(Context context) {
        try (java.io.InputStream stream = context.getAssets().open("extensions.json")) {
            return new org.json.JSONObject(new String(readAll(stream), java.nio.charset.StandardCharsets.UTF_8));
        } catch (java.io.IOException | org.json.JSONException exception) {
            throw new IllegalStateException("extensions.json is missing or broken", exception);
        }
    }

    private static byte[] readAll(java.io.InputStream stream) throws java.io.IOException {
        final java.io.ByteArrayOutputStream buffer = new java.io.ByteArrayOutputStream();
        final byte[] chunk = new byte[8192];
        int read;
        while ((read = stream.read(chunk)) != -1) {
            buffer.write(chunk, 0, read);
        }
        return buffer.toByteArray();
    }

    /**
     * Whether a URL should open inside the app.
     *
     * <p>http(s) only, on a host that is listed as internal and not listed as external.
     * A host matches a rule when it equals it or is a subdomain of it, so listing
     * {@code example.com} covers {@code shop.example.com}.
     */
    static boolean isInternal(Context context, Uri uri) {
        final String scheme = uri.getScheme();
        if (scheme == null) {
            return false;
        }
        if (!"http".equalsIgnoreCase(scheme) && !"https".equalsIgnoreCase(scheme)) {
            return false;
        }
        final String host = uri.getHost();
        if (host == null) {
            return false;
        }
        final String lowered = host.toLowerCase();
        for (String rule : externalHosts(context)) {
            if (matches(lowered, rule)) {
                return false;
            }
        }
        for (String rule : internalHosts(context)) {
            if (matches(lowered, rule)) {
                return true;
            }
        }
        return false;
    }

    private static boolean matches(String host, String rule) {
        if (rule == null || rule.isEmpty()) {
            return false;
        }
        final String pattern = rule.toLowerCase();
        return host.equals(pattern) || host.endsWith("." + pattern);
    }

    /**
     * Turns a launch intent's URL into something to navigate to, or null for "just open
     * the site". Handles both {@code scheme://path} and an https link on our own hosts.
     */
    static String navigationFor(Context context, Uri uri) {
        if (uri == null) {
            return null;
        }
        final String scheme = uri.getScheme();
        if (scheme != null && scheme.equalsIgnoreCase(scheme(context))) {
            String path = uri.getSchemeSpecificPart();
            if (path == null) {
                return null;
            }
            while (path.startsWith("/")) {
                path = path.substring(1);
            }
            final String query = uri.getQuery();
            return origin(context) + "/" + path + (query == null ? "" : "?" + query);
        }
        return isInternal(context, uri) ? uri.toString() : null;
    }

    /** Reads the generated offline page out of the assets. */
    static String offlineHtml(Context context) {
        try (java.io.InputStream stream = context.getAssets().open("offline.html")) {
            return new String(readAll(stream), java.nio.charset.StandardCharsets.UTF_8);
        } catch (java.io.IOException | Resources.NotFoundException exception) {
            // Never leave the user looking at a blank window, even if the asset is gone.
            return "<!doctype html><meta charset=utf-8><body style=\"background:#101014\">";
        }
    }
}
