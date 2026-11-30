package app.nativemirror.shell;

/**
 * Where the push token lives.
 *
 * <p>This class is always compiled, even with {@code "push": false}, so that the bridge
 * and the activity never have to know whether Firebase is in the build. It holds no
 * Firebase types at all — {@code MirrorPushService}, in {@code src/push/java}, is the
 * only file that imports any, and it is only compiled when push is switched on.
 *
 * <p>With push off, {@link #token()} simply stays empty.
 */
public final class MirrorPush {

    private static volatile String token = "";

    private MirrorPush() {
    }

    /** The current FCM registration token, or "" when there is none. */
    public static String token() {
        return token;
    }

    /** Called by MirrorPushService when Firebase issues or rotates a token. */
    public static void setToken(String value) {
        token = value == null ? "" : value;
    }
}
