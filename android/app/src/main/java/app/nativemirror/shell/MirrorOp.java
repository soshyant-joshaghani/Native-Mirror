package app.nativemirror.shell;

import org.json.JSONException;
import org.json.JSONObject;

/** One channel op of an extension. */
public interface MirrorOp {

    /**
     * Called on the main thread with the request's {@code args} (an object, empty when the page sent none). The
     * handler answers through {@code reply} exactly once, now or later, from any thread. A JSONException or
     * RuntimeException thrown here is answered {@code failed}.
     */
    void handle(JSONObject args, MirrorReply reply) throws JSONException;
}
