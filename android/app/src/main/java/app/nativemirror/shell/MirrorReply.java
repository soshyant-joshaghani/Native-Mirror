package app.nativemirror.shell;

/** The answer to one request. The first call wins; later ones are ignored. Any thread. */
public interface MirrorReply {

    String BAD_REQUEST = "bad_request";
    String UNKNOWN_OP = "unknown_op";
    String BUSY = "busy";
    /** The user said no. */
    String DENIED = "denied";
    /** This build cannot. */
    String UNAVAILABLE = "unavailable";
    /** Something went wrong; the message says what. */
    String FAILED = "failed";
    /** The shell is too old for this op. */
    String UPDATE_REQUIRED = "update_required";

    /** {@code {"id", "ok": true, "data": data}}; data is a JSONObject, a JSONArray, or null for {@code {}}. */
    void ok(Object data);

    /** {@code {"id", "ok": false, "error": {"code", "message"}}}. */
    void fail(String code, String message);
}
