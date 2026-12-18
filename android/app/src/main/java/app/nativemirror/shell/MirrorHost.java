package app.nativemirror.shell;

import android.app.Activity;
import android.view.ViewGroup;

import org.json.JSONObject;

/** What the shell gives an extension. Every method is for the main thread unless it says otherwise. */
public interface MirrorHost {

    /** The one activity, for dialogs, intents and resources. */
    Activity activity();

    /** The full-screen frame the page sits in, for a native screen of the extension's own. */
    ViewGroup root();

    /** Hides or shows the page. A hidden page keeps its state. */
    void setPageVisible(boolean visible);

    /** The app.json field this extension reads ({@code "installer"}, ...), or null when the build has none. */
    JSONObject config(String field);

    /** The store this build was made for: a stores.json id, or {@code direct}. */
    String store();

    /** True for a {@code dev} build: http is allowed and the inspector is on. False for every release. */
    boolean devBuild();

    /**
     * Answers requests for {@code op} ({@code [a-z_.]{1,48}}) with {@code handler}. One extension per op;
     * {@code hello} is the shell's own.
     */
    void op(String op, MirrorOp handler);

    /** Adds an ability to the list {@code hello} answers with. */
    void ability(String name);

    /** Sends {@code {"event": event, "data": data}} to the page. Any thread. */
    void emit(String event, JSONObject data);
}
