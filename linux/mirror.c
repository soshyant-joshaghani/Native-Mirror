/*
 * native-mirror — Linux client.
 *
 * A GtkApplicationWindow holding one WebKitWebView. GTK 3 and WebKitGTK are the desktop's
 * own window toolkit and its own browser engine, so nothing else is linked.
 *
 * Everything app-specific arrives through .generated/mirror_config.h, which ctrl renders
 * before calling the compiler. There is no runtime config.
 *
 * The secure channel (CONTRACT.md of the installer kit, section 1): the page sends JSON texts with
 * window.webkit.messageHandlers.nativeMirror.postMessage(text) and hears answers and events through
 * window.__nativeMirror.receive(text), which it defines. WebKitGTK hands a page's frames the same
 * message handler and does not say which frame wrote, so this client answers only `hello` and no
 * extension is built in (ctrl refuses one): the check here is that the view shows the build's
 * exact origin, and answers go to the main frame only.
 *
 * STATUS: untested. Written against the documented GTK 3 and WebKitGTK 4.x C APIs, but
 * never compiled — this project is developed on Windows. If it builds and runs, move
 * linux to "ready" in __ctrl__/platforms.json.
 */

#include <gtk/gtk.h>
#include <webkit2/webkit2.h>

#include <math.h>
#include <string.h>
#include <sys/utsname.h>

#include "mirror_config.h"

static const char *const kInternalHosts[] = MIRROR_INTERNAL_HOSTS;
static const char *const kExternalHosts[] = MIRROR_EXTERNAL_HOSTS;

static GtkApplication *g_app = NULL;
static GtkWidget *g_window = NULL;
static WebKitWebView *g_web = NULL;
static gboolean g_showing_offline = FALSE;

/* ---------------------------------------------------------------------------------------
 * Host matching: the same rule as every other client. A host matches when it equals the
 * rule or is a subdomain of it, so "example.com" covers "shop.example.com".
 * ------------------------------------------------------------------------------------ */

static gboolean host_matches(const char *host, const char *rule) {
    if (rule == NULL || *rule == '\0' || host == NULL) {
        return FALSE;
    }
    if (g_ascii_strcasecmp(host, rule) == 0) {
        return TRUE;
    }
    const size_t host_length = strlen(host);
    const size_t rule_length = strlen(rule);
    return host_length > rule_length + 1
           && host[host_length - rule_length - 1] == '.'
           && g_ascii_strcasecmp(host + host_length - rule_length, rule) == 0;
}

static gboolean is_internal(const char *uri) {
    if (uri == NULL) {
        return FALSE;
    }
    /* A release refuses cleartext: an http link, even to the site itself, goes to the browser. */
    if (!g_str_has_prefix(uri, "https://") && !(MIRROR_DEV_BUILD && g_str_has_prefix(uri, "http://"))) {
        return FALSE;
    }
    char *host = NULL;
    /* g_uri_parse is in GLib 2.66+; the host is all we need from it. */
    GUri *parsed = g_uri_parse(uri, G_URI_FLAGS_NONE, NULL);
    if (parsed == NULL) {
        return FALSE;
    }
    host = g_strdup(g_uri_get_host(parsed));
    g_uri_unref(parsed);
    if (host == NULL) {
        return FALSE;
    }

    gboolean internal = FALSE;
    for (gsize i = 0; i < G_N_ELEMENTS(kExternalHosts); i++) {
        if (host_matches(host, kExternalHosts[i])) {
            g_free(host);
            return FALSE;
        }
    }
    for (gsize i = 0; i < G_N_ELEMENTS(kInternalHosts); i++) {
        if (host_matches(host, kInternalHosts[i])) {
            internal = TRUE;
            break;
        }
    }
    g_free(host);
    return internal;
}

static void open_outside(const char *uri) {
    GError *error = NULL;
    /* Hands the URI to the desktop: the browser for https, the mail client for mailto. */
    if (!g_app_info_launch_default_for_uri(uri, NULL, &error)) {
        g_warning("could not open %s: %s", uri, error ? error->message : "unknown error");
        g_clear_error(&error);
    }
}

/* ---------------------------------------------------------------------------------------
 * Navigation
 * ------------------------------------------------------------------------------------ */

static void navigate(const char *uri) {
    g_showing_offline = FALSE;
    webkit_web_view_load_uri(g_web, uri);
}

static void show_offline(void) {
    g_showing_offline = TRUE;
    webkit_web_view_load_html(g_web, MIRROR_OFFLINE_HTML, MIRROR_ORIGIN);
}

static gboolean on_decide_policy(WebKitWebView *view,
                                 WebKitPolicyDecision *decision,
                                 WebKitPolicyDecisionType type,
                                 gpointer user_data) {
    (void) view;
    (void) user_data;

    if (type != WEBKIT_POLICY_DECISION_TYPE_NAVIGATION_ACTION
        && type != WEBKIT_POLICY_DECISION_TYPE_NEW_WINDOW_ACTION) {
        return FALSE;
    }

    WebKitNavigationPolicyDecision *navigation = WEBKIT_NAVIGATION_POLICY_DECISION(decision);
    WebKitNavigationAction *action = webkit_navigation_policy_decision_get_navigation_action(navigation);
    WebKitURIRequest *request = webkit_navigation_action_get_request(action);
    const char *uri = webkit_uri_request_get_uri(request);

    /* The offline page is loaded as HTML with no URI of its own. */
    if (uri == NULL || g_str_has_prefix(uri, "about:")) {
        return FALSE;
    }

    if (is_internal(uri)) {
        if (type == WEBKIT_POLICY_DECISION_TYPE_NEW_WINDOW_ACTION) {
            /* target=_blank on our own site stays in the one window. */
            webkit_policy_decision_ignore(decision);
            navigate(uri);
            return TRUE;
        }
        return FALSE;
    }

    /* Another site, mailto:, tel:: the desktop's job, not ours. */
    webkit_policy_decision_ignore(decision);
    open_outside(uri);
    return TRUE;
}

static gboolean on_load_failed(WebKitWebView *view,
                               WebKitLoadEvent event,
                               gchar *failing_uri,
                               GError *error,
                               gpointer user_data) {
    (void) view;
    (void) event;
    (void) failing_uri;
    (void) user_data;

    /* A cancelled load is the policy handler above doing its job. */
    if (error != NULL && error->code == WEBKIT_POLICY_ERROR_CANNOT_SHOW_URI) {
        return FALSE;
    }
    if (!g_showing_offline) {
        show_offline();
    }
    return TRUE;
}

/* The offline page's Try again button, through window.webkit.messageHandlers.mirror. */
static void on_script_message(WebKitUserContentManager *manager,
                              WebKitJavascriptResult *result,
                              gpointer user_data) {
    (void) manager;
    (void) user_data;

    if (!g_showing_offline) {
        return;
    }
    JSCValue *value = webkit_javascript_result_get_js_value(result);
    char *message = jsc_value_to_string(value);
    if (message != NULL && strcmp(message, "retry") == 0) {
        navigate(MIRROR_URL);
    }
    g_free(message);
}

/* ---------------------------------------------------------------------------------------
 * The channel
 * ------------------------------------------------------------------------------------ */

#define CHANNEL_PROTOCOL 1
#define CHANNEL_MAX_BYTES (64 * 1024)
#define CHANNEL_MAX_PER_SECOND 30

static JSCContext *g_json = NULL;
static gint64 g_served[CHANNEL_MAX_PER_SECOND];
static int g_next_served = 0;

/* scheme://host[:port], lowercased, the default port left out. NULL when the URI has no host. */
static char *origin_of(const char *uri) {
    GUri *parsed = uri != NULL ? g_uri_parse(uri, G_URI_FLAGS_NONE, NULL) : NULL;
    if (parsed == NULL) {
        return NULL;
    }
    const char *host = g_uri_get_host(parsed);
    char *out = NULL;
    if (host != NULL && *host != '\0') {
        char *scheme = g_ascii_strdown(g_uri_get_scheme(parsed), -1);
        char *lower = g_ascii_strdown(host, -1);
        const int port = g_uri_get_port(parsed);
        const gboolean is_default = port == -1
                                    || (strcmp(scheme, "https") == 0 && port == 443)
                                    || (strcmp(scheme, "http") == 0 && port == 80);
        out = is_default ? g_strdup_printf("%s://%s", scheme, lower)
                         : g_strdup_printf("%s://%s:%d", scheme, lower, port);
        g_free(lower);
        g_free(scheme);
    }
    g_uri_unref(parsed);
    return out;
}

static gboolean shows_build_origin(void) {
    char *origin = origin_of(webkit_web_view_get_uri(g_web));
    const gboolean ours = origin != NULL && !g_showing_offline && strcmp(origin, MIRROR_ORIGIN) == 0;
    g_free(origin);
    return ours;
}

/* At most CHANNEL_MAX_PER_SECOND requests in any second. */
static gboolean admit(void) {
    const gint64 now = g_get_monotonic_time();
    gint64 *oldest = &g_served[g_next_served];
    if (*oldest != 0 && now - *oldest < G_USEC_PER_SEC) {
        return FALSE;
    }
    *oldest = now;
    g_next_served = (g_next_served + 1) % CHANNEL_MAX_PER_SECOND;
    return TRUE;
}

/* Hands one JSON text to the main frame's window.__nativeMirror.receive, if it still shows our origin. */
static void send_to_page(JSCValue *envelope) {
    if (!shows_build_origin()) {
        return;
    }
    char *text = jsc_value_to_json(envelope, 0);
    JSCValue *as_string = jsc_value_new_string(g_json, text);
    char *literal = jsc_value_to_json(as_string, 0);
    char *script = g_strdup_printf(
        "window.__nativeMirror && window.__nativeMirror.receive(%s)", literal);
#if WEBKIT_CHECK_VERSION(2, 40, 0)
    webkit_web_view_evaluate_javascript(g_web, script, -1, NULL, NULL, NULL, NULL, NULL);
#else
    webkit_web_view_run_javascript(g_web, script, NULL, NULL, NULL);
#endif
    g_free(script);
    g_free(literal);
    g_object_unref(as_string);
    g_free(text);
}

static void reply_ok(double id, JSCValue *data) {
    JSCValue *envelope = jsc_value_new_object(g_json, NULL, NULL);
    JSCValue *id_value = jsc_value_new_number(g_json, id);
    JSCValue *ok = jsc_value_new_boolean(g_json, TRUE);
    jsc_value_object_set_property(envelope, "id", id_value);
    jsc_value_object_set_property(envelope, "ok", ok);
    jsc_value_object_set_property(envelope, "data", data);
    send_to_page(envelope);
    g_object_unref(ok);
    g_object_unref(id_value);
    g_object_unref(envelope);
}

static void reply_fail(double id, const char *code, const char *message) {
    JSCValue *envelope = jsc_value_new_object(g_json, NULL, NULL);
    JSCValue *error = jsc_value_new_object(g_json, NULL, NULL);
    JSCValue *id_value = jsc_value_new_number(g_json, id);
    JSCValue *ok = jsc_value_new_boolean(g_json, FALSE);
    JSCValue *code_value = jsc_value_new_string(g_json, code);
    JSCValue *message_value = jsc_value_new_string(g_json, message);
    jsc_value_object_set_property(error, "code", code_value);
    jsc_value_object_set_property(error, "message", message_value);
    jsc_value_object_set_property(envelope, "id", id_value);
    jsc_value_object_set_property(envelope, "ok", ok);
    jsc_value_object_set_property(envelope, "error", error);
    send_to_page(envelope);
    g_object_unref(message_value);
    g_object_unref(code_value);
    g_object_unref(ok);
    g_object_unref(id_value);
    g_object_unref(error);
    g_object_unref(envelope);
}

static JSCValue *hello(void) {
    struct utsname machine;
    const char *abi = NULL;
    if (uname(&machine) == 0) {
        abi = strcmp(machine.machine, "aarch64") == 0 ? "arm64" : machine.machine;
    }
    char *json = g_strdup_printf(
        "{\"kit\":\"%s\",\"protocol\":%d,\"app\":\"%s\",\"build\":%d,\"store\":\"%s\","
        "\"platform\":\"linux\",\"abilities\":[],\"abis\":[%s%s%s]}",
        MIRROR_KIT_VERSION, CHANNEL_PROTOCOL, MIRROR_VERSION, MIRROR_VERSION_CODE, MIRROR_STORE,
        abi ? "\"" : "", abi ? abi : "", abi ? "\"" : "");
    JSCValue *data = jsc_value_new_from_json(g_json, json);
    g_free(json);
    return data;
}

static gboolean valid_op(const char *op) {
    const size_t length = strlen(op);
    if (length == 0 || length > 48) {
        return FALSE;
    }
    for (size_t i = 0; i < length; i++) {
        if (!((op[i] >= 'a' && op[i] <= 'z') || op[i] == '_' || op[i] == '.')) {
            return FALSE;
        }
    }
    return TRUE;
}

static void on_channel_message(WebKitUserContentManager *manager,
                               WebKitJavascriptResult *result,
                               gpointer user_data) {
    (void) manager;
    (void) user_data;

    if (!shows_build_origin()) {
        return;
    }
    JSCValue *value = webkit_javascript_result_get_js_value(result);
    if (!jsc_value_is_string(value)) {
        return;
    }
    char *text = jsc_value_to_string(value);
    if (text == NULL || strlen(text) > CHANNEL_MAX_BYTES) {
        g_free(text);
        return;
    }
    JSCValue *message = jsc_value_new_from_json(g_json, text);
    g_free(text);
    jsc_context_clear_exception(g_json);
    if (message == NULL || !jsc_value_is_object(message) || jsc_value_is_array(message)
        || jsc_value_is_null(message)) {
        g_clear_object(&message);
        return;
    }

    /* Without a usable id there is nothing to answer to. */
    JSCValue *id_value = jsc_value_object_get_property(message, "id");
    const double id = jsc_value_is_number(id_value) ? jsc_value_to_double(id_value) : 0;
    g_object_unref(id_value);
    if (id < 1 || id > 2147483648.0 || floor(id) != id) {
        g_object_unref(message);
        return;
    }
    if (!admit()) {
        reply_fail(id, "busy", "too many requests");
        g_object_unref(message);
        return;
    }

    char **keys = jsc_value_object_enumerate_properties(message);
    for (char **key = keys; key != NULL && *key != NULL; key++) {
        if (strcmp(*key, "id") != 0 && strcmp(*key, "op") != 0 && strcmp(*key, "args") != 0) {
            char *why = g_strdup_printf("unknown field %s", *key);
            reply_fail(id, "bad_request", why);
            g_free(why);
            g_strfreev(keys);
            g_object_unref(message);
            return;
        }
    }
    g_strfreev(keys);

    JSCValue *op_value = jsc_value_object_get_property(message, "op");
    JSCValue *args = jsc_value_object_get_property(message, "args");
    char *op = jsc_value_is_string(op_value) ? jsc_value_to_string(op_value) : NULL;
    const gboolean args_ok = jsc_value_is_undefined(args)
                             || (jsc_value_is_object(args) && !jsc_value_is_array(args)
                                 && !jsc_value_is_null(args));
    if (op == NULL || !valid_op(op)) {
        reply_fail(id, "bad_request", "op is [a-z_.]{1,48}");
    } else if (!args_ok) {
        reply_fail(id, "bad_request", "args is an object");
    } else if (strcmp(op, "hello") == 0) {
        JSCValue *data = hello();
        reply_ok(id, data);
        g_object_unref(data);
    } else {
        char *why = g_strdup_printf("no op %s", op);
        reply_fail(id, "unknown_op", why);
        g_free(why);
    }
    g_free(op);
    g_object_unref(args);
    g_object_unref(op_value);
    g_object_unref(message);
}

/* ---------------------------------------------------------------------------------------
 * Page notifications -> the desktop's own notifier, through GNotification. No libnotify:
 * GIO already has this, and WKWebView-based clients cannot do it at all.
 * ------------------------------------------------------------------------------------ */

#if MIRROR_NOTIFICATIONS
static gboolean on_show_notification(WebKitWebView *view,
                                     WebKitNotification *notification,
                                     gpointer user_data) {
    (void) view;
    (void) user_data;

    const char *title = webkit_notification_get_title(notification);
    const char *body = webkit_notification_get_body(notification);

    GNotification *native = g_notification_new(title != NULL ? title : MIRROR_APP_NAME);
    if (body != NULL) {
        g_notification_set_body(native, body);
    }
    g_notification_set_priority(native, G_NOTIFICATION_PRIORITY_NORMAL);
    g_application_send_notification(G_APPLICATION(g_app), NULL, native);
    g_object_unref(native);

    /* TRUE: we showed it, so WebKit should not try to. */
    return TRUE;
}
#endif

/* ---------------------------------------------------------------------------------------
 * Permissions. WebKitGTK has no system prompt of its own, so the app has to ask — a
 * webview that silently granted the camera would be worse than one that silently denied.
 * ------------------------------------------------------------------------------------ */

static gboolean on_permission_request(WebKitWebView *view,
                                      WebKitPermissionRequest *request,
                                      gpointer user_data) {
    (void) view;
    (void) user_data;

    /* Only the build's own origin may ask; WebKitGTK does not say which frame did, so a page
       elsewhere is refused outright and the user is asked only about our own. */
    if (!shows_build_origin()) {
        webkit_permission_request_deny(request);
        return TRUE;
    }

    const char *what = NULL;
    if (WEBKIT_IS_GEOLOCATION_PERMISSION_REQUEST(request)) {
        what = "know your location";
    } else if (WEBKIT_IS_USER_MEDIA_PERMISSION_REQUEST(request)) {
        what = "use your camera and microphone";
    } else if (WEBKIT_IS_NOTIFICATION_PERMISSION_REQUEST(request)) {
        /* Notifications are bridged to the desktop below; no need to bother the user. */
        webkit_permission_request_allow(request);
        return TRUE;
    } else {
        webkit_permission_request_deny(request);
        return TRUE;
    }

    GtkWidget *dialog = gtk_message_dialog_new(GTK_WINDOW(g_window),
                                               GTK_DIALOG_MODAL | GTK_DIALOG_DESTROY_WITH_PARENT,
                                               GTK_MESSAGE_QUESTION,
                                               GTK_BUTTONS_YES_NO,
                                               "Allow %s to %s?",
                                               MIRROR_APP_NAME,
                                               what);
    const gint answer = gtk_dialog_run(GTK_DIALOG(dialog));
    gtk_widget_destroy(dialog);

    if (answer == GTK_RESPONSE_YES) {
        webkit_permission_request_allow(request);
    } else {
        webkit_permission_request_deny(request);
    }
    return TRUE;
}

/* ---------------------------------------------------------------------------------------
 * Startup
 * ------------------------------------------------------------------------------------ */

static WebKitWebContext *make_context(void) {
    /* A profile under the XDG directories, so cookies, storage and service workers all
       survive a restart — the same promise the other clients make. */
    char *data = g_build_filename(g_get_user_data_dir(), MIRROR_APP_ID, NULL);
    char *cache = g_build_filename(g_get_user_cache_dir(), MIRROR_APP_ID, NULL);

    WebKitWebsiteDataManager *manager =
        webkit_website_data_manager_new("base-data-directory", data,
                                        "base-cache-directory", cache,
                                        NULL);
    WebKitWebContext *context =
        webkit_web_context_new_with_website_data_manager(manager);

    g_object_unref(manager);
    g_free(data);
    g_free(cache);

    WebKitCookieManager *cookies = webkit_web_context_get_cookie_manager(context);
    char *jar = g_build_filename(g_get_user_data_dir(), MIRROR_APP_ID, "cookies.sqlite", NULL);
    webkit_cookie_manager_set_persistent_storage(cookies, jar,
                                                 WEBKIT_COOKIE_PERSISTENT_STORAGE_SQLITE);
    /* The site's own cookies only: an embedded frame from elsewhere gets none. */
    webkit_cookie_manager_set_accept_policy(cookies, WEBKIT_COOKIE_POLICY_ACCEPT_NO_THIRD_PARTY);
    g_free(jar);

    return context;
}

static void configure(WebKitWebView *view) {
    WebKitSettings *settings = webkit_web_view_get_settings(view);

    webkit_settings_set_enable_javascript(settings, TRUE);
    webkit_settings_set_enable_developer_extras(settings, MIRROR_DEVTOOLS);
    webkit_settings_set_enable_write_console_messages_to_stdout(settings, MIRROR_DEVTOOLS);
    webkit_settings_set_javascript_can_open_windows_automatically(settings, TRUE);
    webkit_settings_set_enable_media_stream(settings, TRUE);
    webkit_settings_set_enable_webgl(settings, TRUE);
    webkit_settings_set_enable_smooth_scrolling(settings, TRUE);
    webkit_settings_set_media_playback_requires_user_gesture(settings, FALSE);

#if MIRROR_HAS_USER_AGENT
    const char *current = webkit_settings_get_user_agent(settings);
    char *combined = g_strdup_printf("%s %s", current, MIRROR_USER_AGENT_SUFFIX);
    webkit_settings_set_user_agent(settings, combined);
    g_free(combined);
#endif
}

/* ---------------------------------------------------------------------------------------
 * Light and dark
 * ------------------------------------------------------------------------------------ */

static GDBusProxy *g_portal = NULL;

/* org.freedesktop.appearance color-scheme: 1 prefers dark, 2 prefers light, 0 says nothing
 * (which is also what a desktop without the portal amounts to). */
static guint portal_color_scheme(void) {
    if (g_portal == NULL) {
        return 0;
    }
    GVariant *reply = g_dbus_proxy_call_sync(
        g_portal, "Read",
        g_variant_new("(ss)", "org.freedesktop.appearance", "color-scheme"),
        G_DBUS_CALL_FLAGS_NONE, 500, NULL, NULL);
    if (reply == NULL) {
        return 0;
    }
    GVariant *value = NULL;
    g_variant_get(reply, "(v)", &value);
    g_variant_unref(reply);
    /* Read wraps the number in a variant of its own. */
    while (value != NULL && g_variant_is_of_type(value, G_VARIANT_TYPE_VARIANT)) {
        GVariant *inner = g_variant_get_variant(value);
        g_variant_unref(value);
        value = inner;
    }
    guint scheme = 0;
    if (value != NULL && g_variant_is_of_type(value, G_VARIANT_TYPE_UINT32)) {
        scheme = g_variant_get_uint32(value);
    }
    if (value != NULL) {
        g_variant_unref(value);
    }
    return scheme;
}

static gboolean theme_name_is_dark(void) {
    char *name = NULL;
    g_object_get(gtk_settings_get_default(), "gtk-theme-name", &name, NULL);
    char *lower = name != NULL ? g_ascii_strdown(name, -1) : NULL;
    const gboolean dark = lower != NULL && strstr(lower, "dark") != NULL;
    g_free(lower);
    g_free(name);
    return dark;
}

/* The title bar, the page's prefers-color-scheme and what shows before the page has painted. */
static void apply_theme(void) {
    const guint scheme = portal_color_scheme();
    const gboolean dark = scheme == 1 || (scheme == 0 && theme_name_is_dark());
    g_object_set(gtk_settings_get_default(), "gtk-application-prefer-dark-theme", dark, NULL);

    const unsigned rgb = dark ? MIRROR_DARK_BACKGROUND : MIRROR_LIGHT_BACKGROUND;
    const GdkRGBA background = {
        ((rgb >> 16) & 0xFF) / 255.0,
        ((rgb >> 8) & 0xFF) / 255.0,
        (rgb & 0xFF) / 255.0,
        1.0,
    };
    if (g_web != NULL) {
        webkit_web_view_set_background_color(g_web, &background);
    }
}

static void on_portal_signal(GDBusProxy *proxy, const char *sender, const char *signal,
                             GVariant *parameters, gpointer user_data) {
    (void) proxy;
    (void) sender;
    (void) user_data;
    if (g_strcmp0(signal, "SettingChanged") != 0) {
        return;
    }
    const char *space = NULL;
    const char *key = NULL;
    g_variant_get(parameters, "(&s&sv)", &space, &key, NULL);
    if (g_strcmp0(space, "org.freedesktop.appearance") == 0) {
        apply_theme();
    }
}

static void on_theme_name(GObject *settings, GParamSpec *property, gpointer user_data) {
    (void) settings;
    (void) property;
    (void) user_data;
    apply_theme();
}

/* Follows the desktop between light and dark while the app runs. */
static void watch_theme(void) {
    g_portal = g_dbus_proxy_new_for_bus_sync(
        G_BUS_TYPE_SESSION, G_DBUS_PROXY_FLAGS_DO_NOT_LOAD_PROPERTIES, NULL,
        "org.freedesktop.portal.Desktop", "/org/freedesktop/portal/desktop",
        "org.freedesktop.portal.Settings", NULL, NULL);
    if (g_portal != NULL) {
        g_signal_connect(g_portal, "g-signal", G_CALLBACK(on_portal_signal), NULL);
    }
    g_signal_connect(gtk_settings_get_default(), "notify::gtk-theme-name",
                     G_CALLBACK(on_theme_name), NULL);
    apply_theme();
}

static void on_activate(GtkApplication *app, gpointer user_data) {
    (void) user_data;

    if (g_window != NULL) {
        /* A second launch: present the window that is already here. */
        gtk_window_present(GTK_WINDOW(g_window));
        return;
    }

    g_window = gtk_application_window_new(app);
    gtk_window_set_title(GTK_WINDOW(g_window), MIRROR_APP_NAME);
    gtk_window_set_default_size(GTK_WINDOW(g_window),
                                MIRROR_WINDOW_WIDTH, MIRROR_WINDOW_HEIGHT);
    gtk_widget_set_size_request(g_window,
                                MIRROR_WINDOW_MIN_WIDTH, MIRROR_WINDOW_MIN_HEIGHT);
    gtk_window_set_icon_name(GTK_WINDOW(g_window), MIRROR_APP_ID);

    WebKitUserContentManager *content = webkit_user_content_manager_new();
    webkit_user_content_manager_register_script_message_handler(content, "mirror");
    g_signal_connect(content, "script-message-received::mirror",
                     G_CALLBACK(on_script_message), NULL);
    g_json = jsc_context_new();
    webkit_user_content_manager_register_script_message_handler(content, "nativeMirror");
    g_signal_connect(content, "script-message-received::nativeMirror",
                     G_CALLBACK(on_channel_message), NULL);

    WebKitWebContext *context = make_context();
    g_web = WEBKIT_WEB_VIEW(g_object_new(WEBKIT_TYPE_WEB_VIEW,
                                         "web-context", context,
                                         "user-content-manager", content,
                                         NULL));
    configure(g_web);

    watch_theme();

    g_signal_connect(g_web, "decide-policy", G_CALLBACK(on_decide_policy), NULL);
    g_signal_connect(g_web, "load-failed", G_CALLBACK(on_load_failed), NULL);
    g_signal_connect(g_web, "permission-request", G_CALLBACK(on_permission_request), NULL);
#if MIRROR_NOTIFICATIONS
    g_signal_connect(g_web, "show-notification", G_CALLBACK(on_show_notification), NULL);
#endif

    gtk_container_add(GTK_CONTAINER(g_window), GTK_WIDGET(g_web));
    gtk_widget_show_all(g_window);

    navigate(MIRROR_URL);
}

/* GApplication hands a URL from the command line, or from a desktop link, to "open". */
static void on_open(GApplication *app, GFile **files, gint count, const gchar *hint,
                    gpointer user_data) {
    (void) hint;
    (void) user_data;

    g_application_activate(app);
    for (gint i = 0; i < count; i++) {
        char *uri = g_file_get_uri(files[i]);
        if (is_internal(uri)) {
            navigate(uri);
            g_free(uri);
            return;
        }
        g_free(uri);
    }
}

int main(int argc, char **argv) {
    /* G_APPLICATION_HANDLES_OPEN so a link can be passed in; the single-instance
       behaviour that comes with GtkApplication is what makes that land in this process. */
    g_app = gtk_application_new(MIRROR_BUNDLE_ID, G_APPLICATION_HANDLES_OPEN);
    g_signal_connect(g_app, "activate", G_CALLBACK(on_activate), NULL);
    g_signal_connect(g_app, "open", G_CALLBACK(on_open), NULL);

    const int status = g_application_run(G_APPLICATION(g_app), argc, argv);
    g_object_unref(g_app);
    return status;
}
