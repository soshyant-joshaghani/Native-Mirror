package app.nativemirror.shell;

/**
 * Code a copy adds to the shell from {@code extensions/android/}, such as the installer kit.
 *
 * <p>ctrl compiles an extension in only for a store whose entry says {@code "extensions": true}, and creates it
 * with its public no-argument constructor when the activity starts. In {@link #attach} it registers the channel
 * ops it answers and the abilities it offers; the page sees the abilities in {@code hello}.
 */
public interface MirrorExtension {

    /** Called once, on the main thread, before the page loads. */
    void attach(MirrorHost host);

    /** The activity came back to the front, for instance from a system settings screen. */
    default void onResume() {
    }

    /** The activity is going away: stop work that holds it. */
    default void onDestroy() {
    }
}
