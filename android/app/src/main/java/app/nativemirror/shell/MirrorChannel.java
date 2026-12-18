package app.nativemirror.shell;

import android.content.pm.PackageInfo;
import android.content.pm.PackageManager;
import android.net.Uri;
import android.os.Build;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.view.View;
import android.view.ViewGroup;
import android.webkit.WebMessage;
import android.webkit.WebMessagePort;
import android.webkit.WebView;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.nio.charset.StandardCharsets;
import java.util.ArrayDeque;
import java.util.Arrays;
import java.util.HashMap;
import java.util.Iterator;
import java.util.Map;
import java.util.TreeSet;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.regex.Pattern;

/**
 * The secure channel between the page and the shell (CONTRACT.md, section 1).
 *
 * <p>The page asks for a port with {@code MirrorBridge.connect()}. The shell makes a fresh
 * {@code createWebMessageChannel} and posts one end to the main frame with {@code postWebMessage}, targeted at
 * the build's exact origin, so no frame and no other origin can receive it; the message's data is
 * {@code native-mirror:port} and the port is {@code ports[0]}. Everything else travels on that port: JSON texts,
 * one request and one answer each, plus events from the shell. Nothing comes in any other way.
 *
 * <p>A message over 64 KiB is dropped unread, at most 30 requests a second are served and the rest are answered
 * {@code busy}, {@code hello} is answered here, and every other op goes to the extension that registered it.
 */
final class MirrorChannel implements MirrorHost {

    static final int PROTOCOL = 1;
    static final String PORT_MESSAGE = "native-mirror:port";

    private static final int MAX_MESSAGE_BYTES = 64 * 1024;
    private static final int MAX_PER_SECOND = 30;
    /** Ports kept open at once: a page that asked again still hears answers on the port it asked on. */
    private static final int MAX_PORTS = 4;
    private static final long MAX_ID = 1L << 31;
    private static final Pattern OP = Pattern.compile("[a-z_.]{1,48}");

    private final MirrorActivity activity;
    private final WebView web;
    private final ViewGroup root;
    private final Handler main = new Handler(Looper.getMainLooper());
    private final Map<String, MirrorOp> ops = new HashMap<>();
    private final TreeSet<String> abilities = new TreeSet<>();
    private final ArrayDeque<WebMessagePort> ports = new ArrayDeque<>();
    private final long[] served = new long[MAX_PER_SECOND];
    private int nextServed;
    private final JSONObject config;
    private MirrorExtension[] extensions = new MirrorExtension[0];

    MirrorChannel(MirrorActivity activity, WebView web, ViewGroup root) {
        this.activity = activity;
        this.web = web;
        this.root = root;
        this.config = MirrorConfig.extensionConfig(activity);
        Arrays.fill(served, Long.MIN_VALUE / 2);
    }

    /** Creates and attaches the extensions this build was compiled with. */
    void attachExtensions() {
        extensions = MirrorExtensions.create();
        for (MirrorExtension extension : extensions) {
            extension.attach(this);
        }
    }

    void onResume() {
        for (MirrorExtension extension : extensions) {
            extension.onResume();
        }
    }

    void onDestroy() {
        for (MirrorExtension extension : extensions) {
            extension.onDestroy();
        }
        closePorts();
    }

    // --- ports ---------------------------------------------------------------------------

    /** MirrorBridge.connect(): offer the main frame a fresh port, if it shows the build's origin. Main thread. */
    void offer() {
        final String current = web.getUrl();
        if (current == null || !MirrorConfig.isBuildOrigin(activity, Uri.parse(current))) {
            return;
        }
        final WebMessagePort[] pair = web.createWebMessageChannel();
        final WebMessagePort mine = pair[0];
        mine.setWebMessageCallback(new WebMessagePort.WebMessageCallback() {
            @Override
            public void onMessage(WebMessagePort port, WebMessage message) {
                receive(port, message.getData());
            }
        }, main);
        ports.addLast(mine);
        while (ports.size() > MAX_PORTS) {
            ports.removeFirst().close();
        }
        web.postWebMessage(new WebMessage(PORT_MESSAGE, new WebMessagePort[]{pair[1]}),
                Uri.parse(MirrorConfig.origin(activity)));
    }

    /** A main-frame navigation started: the document that held the ports is going. */
    void closePorts() {
        for (WebMessagePort port : ports) {
            port.close();
        }
        ports.clear();
    }

    // --- requests ------------------------------------------------------------------------

    private void receive(WebMessagePort port, String text) {
        if (text == null || text.length() > MAX_MESSAGE_BYTES
                || text.getBytes(StandardCharsets.UTF_8).length > MAX_MESSAGE_BYTES) {
            return;
        }
        final JSONObject message;
        try {
            message = new JSONObject(text);
        } catch (JSONException notJson) {
            return;
        }
        // Without a usable id there is nothing to answer to.
        final Object rawId = message.opt("id");
        if (!(rawId instanceof Integer) && !(rawId instanceof Long)) {
            return;
        }
        final long id = ((Number) rawId).longValue();
        if (id < 1 || id > MAX_ID) {
            return;
        }
        final Reply reply = new Reply(port, id);
        if (!admit()) {
            reply.fail(MirrorReply.BUSY, "too many requests");
            return;
        }

        final Object op = message.opt("op");
        final Object args = message.has("args") ? message.opt("args") : new JSONObject();
        final Iterator<String> keys = message.keys();
        while (keys.hasNext()) {
            final String key = keys.next();
            if (!key.equals("id") && !key.equals("op") && !key.equals("args")) {
                reply.fail(MirrorReply.BAD_REQUEST, "unknown field " + key);
                return;
            }
        }
        if (!(op instanceof String) || !OP.matcher((String) op).matches()) {
            reply.fail(MirrorReply.BAD_REQUEST, "op is [a-z_.]{1,48}");
            return;
        }
        if (!(args instanceof JSONObject)) {
            reply.fail(MirrorReply.BAD_REQUEST, "args is an object");
            return;
        }
        if (op.equals("hello")) {
            reply.ok(hello());
            return;
        }
        final MirrorOp handler = ops.get(op);
        if (handler == null) {
            reply.fail(MirrorReply.UNKNOWN_OP, "no op " + op);
            return;
        }
        try {
            handler.handle((JSONObject) args, reply);
        } catch (JSONException | RuntimeException error) {
            reply.fail(MirrorReply.FAILED, String.valueOf(error.getMessage()));
        }
    }

    /** At most MAX_PER_SECOND requests in any second: the one that many requests ago must be a second old. */
    private boolean admit() {
        final long now = SystemClock.elapsedRealtime();
        if (now - served[nextServed] < 1000) {
            return false;
        }
        served[nextServed] = now;
        nextServed = (nextServed + 1) % MAX_PER_SECOND;
        return true;
    }

    private JSONObject hello() {
        final JSONObject data = new JSONObject();
        try {
            final PackageInfo info = activity.getPackageManager().getPackageInfo(activity.getPackageName(), 0);
            final long build = Build.VERSION.SDK_INT >= 28 ? info.getLongVersionCode() : info.versionCode;
            data.put("kit", MirrorConfig.kitVersion(activity));
            data.put("protocol", PROTOCOL);
            data.put("app", info.versionName);
            data.put("build", build);
            data.put("store", store());
            data.put("platform", "android");
            data.put("abilities", new JSONArray(abilities));
            data.put("abis", new JSONArray(Arrays.asList(Build.SUPPORTED_ABIS)));
        } catch (JSONException | PackageManager.NameNotFoundException impossible) {
            throw new IllegalStateException(impossible);
        }
        return data;
    }

    // --- answers -------------------------------------------------------------------------

    private void send(WebMessagePort port, JSONObject envelope) {
        main.post(() -> {
            // A port closed by a navigation, or pushed out by newer ones, takes nothing more.
            if (ports.contains(port)) {
                port.postMessage(new WebMessage(envelope.toString()));
            }
        });
    }

    private final class Reply implements MirrorReply {
        private final WebMessagePort port;
        private final long id;
        private final AtomicBoolean answered = new AtomicBoolean();

        Reply(WebMessagePort port, long id) {
            this.port = port;
            this.id = id;
        }

        @Override
        public void ok(Object data) {
            if (answered.getAndSet(true)) {
                return;
            }
            final JSONObject envelope = new JSONObject();
            try {
                envelope.put("id", id);
                envelope.put("ok", true);
                envelope.put("data", data == null ? new JSONObject() : data);
            } catch (JSONException impossible) {
                throw new IllegalStateException(impossible);
            }
            send(port, envelope);
        }

        @Override
        public void fail(String code, String message) {
            if (answered.getAndSet(true)) {
                return;
            }
            final JSONObject envelope = new JSONObject();
            try {
                envelope.put("id", id);
                envelope.put("ok", false);
                envelope.put("error", new JSONObject().put("code", code).put("message", message == null ? "" : message));
            } catch (JSONException impossible) {
                throw new IllegalStateException(impossible);
            }
            send(port, envelope);
        }
    }

    // --- MirrorHost ----------------------------------------------------------------------

    @Override
    public android.app.Activity activity() {
        return activity;
    }

    @Override
    public ViewGroup root() {
        return root;
    }

    @Override
    public void setPageVisible(boolean visible) {
        web.setVisibility(visible ? View.VISIBLE : View.GONE);
    }

    @Override
    public JSONObject config(String field) {
        return config.optJSONObject(field);
    }

    @Override
    public String store() {
        return MirrorConfig.store(activity);
    }

    @Override
    public boolean devBuild() {
        return MirrorConfig.devBuild(activity);
    }

    @Override
    public void op(String op, MirrorOp handler) {
        if (!OP.matcher(op).matches() || op.equals("hello") || ops.containsKey(op)) {
            throw new IllegalArgumentException("op " + op + " is taken or not [a-z_.]{1,48}");
        }
        ops.put(op, handler);
    }

    @Override
    public void ability(String name) {
        abilities.add(name);
    }

    @Override
    public void emit(String event, JSONObject data) {
        final JSONObject envelope = new JSONObject();
        try {
            envelope.put("event", event);
            envelope.put("data", data == null ? new JSONObject() : data);
        } catch (JSONException impossible) {
            throw new IllegalStateException(impossible);
        }
        main.post(() -> {
            final WebMessagePort newest = ports.peekLast();
            if (newest != null) {
                newest.postMessage(new WebMessage(envelope.toString()));
            }
        });
    }
}
