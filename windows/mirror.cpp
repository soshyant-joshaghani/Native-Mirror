// native-mirror — Windows client.
//
// A Win32 window holding one WebView2. No WinUI, no .NET, no XAML: user32 makes the
// window, the Edge WebView2 that ships with Windows fills it, and everything the page
// cannot do for itself is handled below.
//
// Everything app-specific arrives through .generated/mirror_config.h, which ctrl renders
// from mirror_config.h.tmpl before calling the compiler. There is no runtime config.
//
// The secure channel to the page, and the extensions a build may carry, are in
// mirror_channel.cpp; this file only checks where a message comes from before passing it on.

#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
// ctrl's compile line already defines these; the guards keep a hand-run cl.exe working too.
#ifndef UNICODE
#define UNICODE
#endif
#ifndef _UNICODE
#define _UNICODE
#endif

#include <windows.h>
#include <dwmapi.h>
#include <shellapi.h>
#include <shlwapi.h>
#include <shlobj.h>
#include <objbase.h>
#include <wrl.h>

#include <string>
#include <vector>

#include "WebView2.h"
#include "mirror_channel.h"
#include "mirror_config.h"

using Microsoft::WRL::Callback;
using Microsoft::WRL::ComPtr;

// ---------------------------------------------------------------------------------------------
// State. A single-window app, so file scope is the honest place for it.
// ---------------------------------------------------------------------------------------------

namespace {

constexpr wchar_t kWindowClass[] = L"NativeMirrorWindow." MIRROR_APP_ID_W;
constexpr UINT kTrayCallback = WM_APP + 1;
constexpr UINT kTrayIconId = 1;
constexpr DWORD kCopyDataNavigate = 0x4D52524E;  // 'MRRN'

HWND g_window = nullptr;
HICON g_icon = nullptr;
ComPtr<ICoreWebView2Controller> g_controller;
ComPtr<ICoreWebView2> g_webview;
bool g_tray_added = false;
bool g_showing_offline = false;
std::wstring g_pending_url;

// The hosts that stay inside the app: the site itself plus the app's allow_hosts.
const wchar_t* kInternalHosts[] = MIRROR_INTERNAL_HOSTS;
const wchar_t* kExternalHosts[] = MIRROR_EXTERNAL_HOSTS;

// ---------------------------------------------------------------------------------------------
// Small helpers
// ---------------------------------------------------------------------------------------------

// No WinHTTP dependency: find "://", stop at /, ? or #, then drop any user@ and :port.
std::wstring HostOf(const std::wstring& url) {
    const size_t scheme = url.find(L"://");
    if (scheme == std::wstring::npos) return L"";
    const size_t start = scheme + 3;
    size_t end = url.size();
    for (size_t i = start; i < url.size(); ++i) {
        if (url[i] == L'/' || url[i] == L'?' || url[i] == L'#') { end = i; break; }
    }
    std::wstring authority = url.substr(start, end - start);
    const size_t at = authority.rfind(L'@');
    if (at != std::wstring::npos) authority = authority.substr(at + 1);
    const size_t colon = authority.find(L':');
    if (colon != std::wstring::npos) authority = authority.substr(0, colon);
    for (auto& ch : authority) ch = static_cast<wchar_t>(towlower(ch));
    return authority;
}

bool SchemeIs(const std::wstring& url, const wchar_t* scheme) {
    const size_t length = wcslen(scheme);
    return url.size() > length && _wcsnicmp(url.c_str(), scheme, length) == 0;
}

// A host matches a rule if it is equal to it, or is a subdomain of it.
bool HostMatches(const std::wstring& host, const wchar_t* rule) {
    const std::wstring pattern(rule);
    if (pattern.empty()) return false;
    if (host == pattern) return true;
    return host.size() > pattern.size() + 1 &&
           host.compare(host.size() - pattern.size(), pattern.size(), pattern) == 0 &&
           host[host.size() - pattern.size() - 1] == L'.';
}

bool IsInternal(const std::wstring& url) {
    // A release refuses cleartext: an http link, even to the site itself, goes to the browser.
    const bool web = SchemeIs(url, L"https://") || (MIRROR_DEV_BUILD && SchemeIs(url, L"http://"));
    if (!web) return false;
    const std::wstring host = HostOf(url);
    if (host.empty()) return false;
    for (const wchar_t* rule : kExternalHosts) {
        if (HostMatches(host, rule)) return false;
    }
    for (const wchar_t* rule : kInternalHosts) {
        if (HostMatches(host, rule)) return true;
    }
    return false;
}

void OpenOutside(const std::wstring& url) {
    ShellExecuteW(nullptr, L"open", url.c_str(), nullptr, nullptr, SW_SHOWNORMAL);
}

std::wstring LocalAppDataPath(const wchar_t* leaf) {
    PWSTR base = nullptr;
    std::wstring out;
    if (SUCCEEDED(SHGetKnownFolderPath(FOLDERID_LocalAppData, 0, nullptr, &base))) {
        out.assign(base);
        CoTaskMemFree(base);
    } else {
        wchar_t fallback[MAX_PATH] = {};
        const DWORD written = GetEnvironmentVariableW(L"LOCALAPPDATA", fallback, MAX_PATH);
        out = (written > 0 && written < MAX_PATH) ? fallback : L".";
    }
    out += L"\\";
    out += leaf;
    return out;
}

std::wstring ExePath() {
    std::wstring buffer(MAX_PATH, L'\0');
    for (;;) {
        const DWORD written = GetModuleFileNameW(nullptr, buffer.data(),
                                                 static_cast<DWORD>(buffer.size()));
        if (written == 0) return L"";
        if (written < buffer.size()) { buffer.resize(written); return buffer; }
        buffer.resize(buffer.size() * 2);
    }
}

// ---------------------------------------------------------------------------------------------
// Window geometry, remembered in HKCU so the app opens where it was left.
// ---------------------------------------------------------------------------------------------

#if MIRROR_REMEMBER_WINDOW

constexpr wchar_t kRegistryKey[] = L"Software\\" MIRROR_APP_ID_W;

bool ReadDword(HKEY key, const wchar_t* name, DWORD* value) {
    DWORD size = sizeof(DWORD);
    DWORD type = 0;
    return RegQueryValueExW(key, name, nullptr, &type, reinterpret_cast<LPBYTE>(value), &size)
               == ERROR_SUCCESS && type == REG_DWORD;
}

void SaveGeometry(HWND window) {
    WINDOWPLACEMENT placement{};
    placement.length = sizeof(placement);
    if (!GetWindowPlacement(window, &placement)) return;

    HKEY key = nullptr;
    if (RegCreateKeyExW(HKEY_CURRENT_USER, kRegistryKey, 0, nullptr, 0, KEY_WRITE, nullptr,
                        &key, nullptr) != ERROR_SUCCESS) {
        return;
    }
    const RECT& normal = placement.rcNormalPosition;
    const DWORD values[5] = {
        static_cast<DWORD>(normal.left),
        static_cast<DWORD>(normal.top),
        static_cast<DWORD>(normal.right - normal.left),
        static_cast<DWORD>(normal.bottom - normal.top),
        placement.showCmd == SW_SHOWMAXIMIZED ? 1u : 0u,
    };
    const wchar_t* names[5] = {L"X", L"Y", L"Width", L"Height", L"Maximized"};
    for (int i = 0; i < 5; ++i) {
        RegSetValueExW(key, names[i], 0, REG_DWORD,
                       reinterpret_cast<const BYTE*>(&values[i]), sizeof(DWORD));
    }
    RegCloseKey(key);
}

// Fills rect/maximized with the remembered placement. False means "use the defaults".
bool LoadGeometry(RECT* rect, bool* maximized) {
    HKEY key = nullptr;
    if (RegOpenKeyExW(HKEY_CURRENT_USER, kRegistryKey, 0, KEY_READ, &key) != ERROR_SUCCESS) {
        return false;
    }
    DWORD x = 0, y = 0, width = 0, height = 0, zoomed = 0;
    const bool ok = ReadDword(key, L"X", &x) && ReadDword(key, L"Y", &y) &&
                    ReadDword(key, L"Width", &width) && ReadDword(key, L"Height", &height);
    ReadDword(key, L"Maximized", &zoomed);
    RegCloseKey(key);
    if (!ok || width < 200 || height < 200) return false;

    rect->left = static_cast<LONG>(static_cast<int>(x));
    rect->top = static_cast<LONG>(static_cast<int>(y));
    rect->right = rect->left + static_cast<LONG>(width);
    rect->bottom = rect->top + static_cast<LONG>(height);
    *maximized = zoomed != 0;

    // A monitor that has since been unplugged would put the window out of reach.
    if (!MonitorFromRect(rect, MONITOR_DEFAULTTONULL)) return false;
    return true;
}

#endif  // MIRROR_REMEMBER_WINDOW

// ---------------------------------------------------------------------------------------------
// Deep links. An unpackaged Win32 app cannot claim https://, so it claims its own scheme.
// ---------------------------------------------------------------------------------------------

void RegisterScheme() {
    const std::wstring exe = ExePath();
    if (exe.empty()) return;

    const std::wstring root = std::wstring(L"Software\\Classes\\") + MIRROR_SCHEME_W;
    HKEY key = nullptr;
    if (RegCreateKeyExW(HKEY_CURRENT_USER, root.c_str(), 0, nullptr, 0, KEY_WRITE, nullptr,
                        &key, nullptr) != ERROR_SUCCESS) {
        return;
    }
    const std::wstring description = std::wstring(L"URL:") + MIRROR_APP_NAME_W;
    RegSetValueExW(key, nullptr, 0, REG_SZ,
                   reinterpret_cast<const BYTE*>(description.c_str()),
                   static_cast<DWORD>((description.size() + 1) * sizeof(wchar_t)));
    RegSetValueExW(key, L"URL Protocol", 0, REG_SZ,
                   reinterpret_cast<const BYTE*>(L""), sizeof(wchar_t));
    RegCloseKey(key);

    const std::wstring command_key = root + L"\\shell\\open\\command";
    if (RegCreateKeyExW(HKEY_CURRENT_USER, command_key.c_str(), 0, nullptr, 0, KEY_WRITE,
                        nullptr, &key, nullptr) == ERROR_SUCCESS) {
        const std::wstring command = L"\"" + exe + L"\" \"%1\"";
        RegSetValueExW(key, nullptr, 0, REG_SZ,
                       reinterpret_cast<const BYTE*>(command.c_str()),
                       static_cast<DWORD>((command.size() + 1) * sizeof(wchar_t)));
        RegCloseKey(key);
    }

    const std::wstring icon_key = root + L"\\DefaultIcon";
    if (RegCreateKeyExW(HKEY_CURRENT_USER, icon_key.c_str(), 0, nullptr, 0, KEY_WRITE,
                        nullptr, &key, nullptr) == ERROR_SUCCESS) {
        const std::wstring icon = L"\"" + exe + L"\",0";
        RegSetValueExW(key, nullptr, 0, REG_SZ,
                       reinterpret_cast<const BYTE*>(icon.c_str()),
                       static_cast<DWORD>((icon.size() + 1) * sizeof(wchar_t)));
        RegCloseKey(key);
    }
}

// scheme://some/path -> https://<site>/some/path. An https URL on our own hosts passes through.
std::wstring UrlFromArgument(const std::wstring& argument) {
    if (argument.empty()) return L"";
    const std::wstring prefix = std::wstring(MIRROR_SCHEME_W) + L"://";
    if (SchemeIs(argument, prefix.c_str())) {
        return std::wstring(MIRROR_ORIGIN_W) + L"/" + argument.substr(prefix.size());
    }
    if (IsInternal(argument)) return argument;
    return L"";
}

std::wstring UrlFromCommandLine() {
    int count = 0;
    LPWSTR* parts = CommandLineToArgvW(GetCommandLineW(), &count);
    if (!parts) return L"";
    std::wstring found;
    for (int i = 1; i < count && found.empty(); ++i) {
        found = UrlFromArgument(parts[i]);
    }
    LocalFree(parts);
    return found;
}

// ---------------------------------------------------------------------------------------------
// Page notifications -> a tray balloon. The only native surface an unpackaged app has.
// ---------------------------------------------------------------------------------------------

#if MIRROR_NOTIFICATIONS

void ShowBalloon(const std::wstring& title, const std::wstring& body) {
    NOTIFYICONDATAW data{};
    data.cbSize = sizeof(data);
    data.hWnd = g_window;
    data.uID = kTrayIconId;

    if (!g_tray_added) {
        data.uFlags = NIF_ICON | NIF_TIP | NIF_MESSAGE;
        data.uCallbackMessage = kTrayCallback;
        data.hIcon = g_icon;
        wcsncpy_s(data.szTip, MIRROR_APP_NAME_W, _TRUNCATE);
        if (!Shell_NotifyIconW(NIM_ADD, &data)) return;
        g_tray_added = true;
    }

    NOTIFYICONDATAW balloon{};
    balloon.cbSize = sizeof(balloon);
    balloon.hWnd = g_window;
    balloon.uID = kTrayIconId;
    balloon.uFlags = NIF_INFO;
    balloon.dwInfoFlags = NIIF_USER | NIIF_LARGE_ICON;
    balloon.hBalloonIcon = g_icon;
    wcsncpy_s(balloon.szInfoTitle, title.empty() ? MIRROR_APP_NAME_W : title.c_str(), _TRUNCATE);
    wcsncpy_s(balloon.szInfo, body.c_str(), _TRUNCATE);
    Shell_NotifyIconW(NIM_MODIFY, &balloon);
}

void RemoveTrayIcon() {
    if (!g_tray_added) return;
    NOTIFYICONDATAW data{};
    data.cbSize = sizeof(data);
    data.hWnd = g_window;
    data.uID = kTrayIconId;
    Shell_NotifyIconW(NIM_DELETE, &data);
    g_tray_added = false;
}

#endif  // MIRROR_NOTIFICATIONS

// ---------------------------------------------------------------------------------------------
// Navigation
// ---------------------------------------------------------------------------------------------

void Navigate(const std::wstring& url) {
    if (g_webview && !url.empty()) {
        g_showing_offline = false;
        g_webview->Navigate(url.c_str());
    } else {
        g_pending_url = url;
    }
}

void ShowOffline() {
    if (!g_webview) return;
    g_showing_offline = true;
    g_webview->NavigateToString(MIRROR_OFFLINE_HTML);
}

void FocusWindow() {
    if (!g_window) return;
    if (IsIconic(g_window)) ShowWindow(g_window, SW_RESTORE);
    SetForegroundWindow(g_window);
}

void ResizeWebView() {
    if (!g_controller || !g_window) return;
    RECT bounds{};
    GetClientRect(g_window, &bounds);
    g_controller->put_Bounds(bounds);
}

// ---------------------------------------------------------------------------------------------
// WebView2 wiring
// ---------------------------------------------------------------------------------------------

void ApplySettings() {
    ComPtr<ICoreWebView2Settings> settings;
    if (FAILED(g_webview->get_Settings(&settings)) || !settings) return;

    settings->put_IsScriptEnabled(TRUE);
    settings->put_IsWebMessageEnabled(TRUE);
    settings->put_AreDefaultScriptDialogsEnabled(TRUE);
    settings->put_IsStatusBarEnabled(FALSE);
    settings->put_AreDevToolsEnabled(MIRROR_DEVTOOLS ? TRUE : FALSE);
    settings->put_AreDefaultContextMenusEnabled(MIRROR_CONTEXT_MENU ? TRUE : FALSE);
    settings->put_IsZoomControlEnabled(MIRROR_ZOOM ? TRUE : FALSE);

    // Alt+Left, Alt+Right, F5 and friends: this is how a mirror gets back navigation.
    ComPtr<ICoreWebView2Settings3> keys;
    if (SUCCEEDED(settings.As(&keys)) && keys) {
        keys->put_AreBrowserAcceleratorKeysEnabled(TRUE);
    }

#if defined(__ICoreWebView2Profile3_INTERFACE_DEFINED__)
    // Third-party cookies: WebView2 has no switch that refuses them all, so the strict tracking
    // prevention level is the nearest it offers. It blocks the cookies and storage of known trackers
    // in frames from elsewhere; the site's own cookies are untouched.
    ComPtr<ICoreWebView2_13> with_profile;
    ComPtr<ICoreWebView2Profile> profile;
    ComPtr<ICoreWebView2Profile3> tracking;
    if (SUCCEEDED(g_webview.As(&with_profile)) && SUCCEEDED(with_profile->get_Profile(&profile)) &&
        SUCCEEDED(profile.As(&tracking))) {
        tracking->put_PreferredTrackingPreventionLevel(COREWEBVIEW2_TRACKING_PREVENTION_LEVEL_STRICT);
    }
#endif

#if MIRROR_HAS_USER_AGENT
    ComPtr<ICoreWebView2Settings2> agent;
    if (SUCCEEDED(settings.As(&agent)) && agent) {
        LPWSTR current = nullptr;
        if (SUCCEEDED(agent->get_UserAgent(&current)) && current) {
            const std::wstring combined = std::wstring(current) + L" " + MIRROR_USER_AGENT_SUFFIX_W;
            CoTaskMemFree(current);
            agent->put_UserAgent(combined.c_str());
        }
    }
#endif
}

void HookEvents() {
    EventRegistrationToken token{};

    // Links off our own hosts belong in the user's browser, not in the app frame.
    g_webview->add_NavigationStarting(
        Callback<ICoreWebView2NavigationStartingEventHandler>(
            [](ICoreWebView2*, ICoreWebView2NavigationStartingEventArgs* args) -> HRESULT {
                LPWSTR raw = nullptr;
                if (FAILED(args->get_Uri(&raw)) || !raw) return S_OK;
                const std::wstring url(raw);
                CoTaskMemFree(raw);

                if (url.rfind(L"about:", 0) == 0 || url.rfind(L"data:", 0) == 0) return S_OK;
                if (IsInternal(url)) return S_OK;

                // tel:, mailto:, sms:, and every other host: hand it to the shell.
                args->put_Cancel(TRUE);
                OpenOutside(url);
                return S_OK;
            })
            .Get(),
        &token);

    g_webview->add_NavigationCompleted(
        Callback<ICoreWebView2NavigationCompletedEventHandler>(
            [](ICoreWebView2*, ICoreWebView2NavigationCompletedEventArgs* args) -> HRESULT {
                BOOL success = FALSE;
                args->get_IsSuccess(&success);
                if (success || g_showing_offline) return S_OK;

                COREWEBVIEW2_WEB_ERROR_STATUS status =
                    COREWEBVIEW2_WEB_ERROR_STATUS_UNKNOWN;
                args->get_WebErrorStatus(&status);
                // A cancelled navigation is the handler above doing its job, not a failure.
                if (status != COREWEBVIEW2_WEB_ERROR_STATUS_OPERATION_CANCELED) ShowOffline();
                return S_OK;
            })
            .Get(),
        &token);

    // target=_blank: our own hosts stay in the window, anything else opens outside.
    g_webview->add_NewWindowRequested(
        Callback<ICoreWebView2NewWindowRequestedEventHandler>(
            [](ICoreWebView2* sender, ICoreWebView2NewWindowRequestedEventArgs* args) -> HRESULT {
                LPWSTR raw = nullptr;
                if (FAILED(args->get_Uri(&raw)) || !raw) return S_OK;
                const std::wstring url(raw);
                CoTaskMemFree(raw);

                args->put_Handled(TRUE);
                if (IsInternal(url)) {
                    sender->Navigate(url.c_str());
                } else {
                    OpenOutside(url);
                }
                return S_OK;
            })
            .Get(),
        &token);

    // A new document: answers the channel still owes the old one are dropped.
    g_webview->add_ContentLoading(
        Callback<ICoreWebView2ContentLoadingEventHandler>(
            [](ICoreWebView2*, ICoreWebView2ContentLoadingEventArgs*) -> HRESULT {
                mirror::channel::DocumentChanged();
                return S_OK;
            })
            .Get(),
        &token);

    // window.chrome.webview.postMessage. This event is the top-level document's only: a frame's
    // messages go to its own ICoreWebView2Frame, which the shell never listens to. Of those, the
    // channel takes only the ones whose document is at the build's exact origin; the offline page,
    // which has no origin, may only say "retry".
    g_webview->add_WebMessageReceived(
        Callback<ICoreWebView2WebMessageReceivedEventHandler>(
            [](ICoreWebView2*, ICoreWebView2WebMessageReceivedEventArgs* args) -> HRESULT {
                LPWSTR raw_source = nullptr;
                if (FAILED(args->get_Source(&raw_source)) || !raw_source) return S_OK;
                const std::wstring source(raw_source);
                CoTaskMemFree(raw_source);

                LPWSTR raw = nullptr;
                if (FAILED(args->TryGetWebMessageAsString(&raw)) || !raw) return S_OK;
                const std::wstring message(raw);
                CoTaskMemFree(raw);

                if (mirror::channel::IsBuildOrigin(source)) {
                    mirror::channel::Receive(message);
                } else if (g_showing_offline && message == L"retry") {
                    Navigate(MIRROR_URL_W);
                }
                return S_OK;
            })
            .Get(),
        &token);

    // The camera, the microphone, the location and the rest: only the build's own origin may
    // ask, and WebView2 then asks the user. A frame from elsewhere is refused without a prompt.
    g_webview->add_PermissionRequested(
        Callback<ICoreWebView2PermissionRequestedEventHandler>(
            [](ICoreWebView2*, ICoreWebView2PermissionRequestedEventArgs* args) -> HRESULT {
                LPWSTR raw = nullptr;
                if (FAILED(args->get_Uri(&raw)) || !raw) {
                    args->put_State(COREWEBVIEW2_PERMISSION_STATE_DENY);
                    return S_OK;
                }
                const std::wstring uri(raw);
                CoTaskMemFree(raw);
                if (!mirror::channel::IsBuildOrigin(uri)) {
                    args->put_State(COREWEBVIEW2_PERMISSION_STATE_DENY);
                }
                return S_OK;
            })
            .Get(),
        &token);

// Notifications arrived in ICoreWebView2_24. An older SDK header simply leaves this out
// rather than failing to compile.
#if MIRROR_NOTIFICATIONS && defined(__ICoreWebView2_24_INTERFACE_DEFINED__)
    // new Notification(...) from the page. WebView2 would otherwise show nothing at all.
    ComPtr<ICoreWebView2_24> notifier;
    if (SUCCEEDED(g_webview.As(&notifier)) && notifier) {
        notifier->add_NotificationReceived(
            Callback<ICoreWebView2NotificationReceivedEventHandler>(
                [](ICoreWebView2*, ICoreWebView2NotificationReceivedEventArgs* args) -> HRESULT {
                    ComPtr<ICoreWebView2Notification> notification;
                    if (FAILED(args->get_Notification(&notification)) || !notification) {
                        return S_OK;
                    }
                    LPWSTR title = nullptr;
                    LPWSTR body = nullptr;
                    notification->get_Title(&title);
                    notification->get_Body(&body);
                    ShowBalloon(title ? title : L"", body ? body : L"");
                    if (title) CoTaskMemFree(title);
                    if (body) CoTaskMemFree(body);

                    notification->ReportShown();
                    args->put_Handled(TRUE);
                    return S_OK;
                })
                .Get(),
            &token);
    }
#endif
}

// ---------------------------------------------------------------------------------------------
// Light and dark
// ---------------------------------------------------------------------------------------------

// Whether Windows shows apps dark. The page's prefers-color-scheme follows the same setting.
bool SystemUsesDark() {
    DWORD light = 1;
    DWORD size = sizeof(light);
    RegGetValueW(HKEY_CURRENT_USER,
                 L"Software\\Microsoft\\Windows\\CurrentVersion\\Themes\\Personalize",
                 L"AppsUseLightTheme", RRF_RT_REG_DWORD, nullptr, &light, &size);
    return light == 0;
}

COLORREF ColorOf(unsigned rgb) { return RGB((rgb >> 16) & 0xFF, (rgb >> 8) & 0xFF, rgb & 0xFF); }

// Text that reads on `rgb`.
COLORREF InkOn(unsigned rgb) {
    const unsigned luminance =
        (299 * ((rgb >> 16) & 0xFF) + 587 * ((rgb >> 8) & 0xFF) + 114 * (rgb & 0xFF)) / 1000;
    return luminance >= 153 ? RGB(0x10, 0x10, 0x14) : RGB(0xEC, 0xEE, 0xF5);
}

unsigned CurrentBackground() {
    return SystemUsesDark() ? MIRROR_DARK_BACKGROUND : MIRROR_LIGHT_BACKGROUND;
}

// The title bar, the window behind the page and the webview before it has painted, in the current mode's colours.
void ApplyTheme(HWND window) {
    const bool dark_mode = SystemUsesDark();
    const unsigned surface = dark_mode ? MIRROR_DARK_SURFACE : MIRROR_LIGHT_SURFACE;
    const unsigned background = CurrentBackground();

    const BOOL dark = dark_mode ? TRUE : FALSE;
    DwmSetWindowAttribute(window, 20 /* DWMWA_USE_IMMERSIVE_DARK_MODE */, &dark, sizeof(dark));
    // Build 22000+ only; older Windows simply ignores these two.
    const COLORREF caption = ColorOf(surface);
    DwmSetWindowAttribute(window, 35 /* DWMWA_CAPTION_COLOR */, &caption, sizeof(caption));
    const COLORREF text = InkOn(surface);
    DwmSetWindowAttribute(window, 36 /* DWMWA_TEXT_COLOR */, &text, sizeof(text));

    const HBRUSH previous = reinterpret_cast<HBRUSH>(SetClassLongPtrW(
        window, GCLP_HBRBACKGROUND,
        reinterpret_cast<LONG_PTR>(CreateSolidBrush(ColorOf(background)))));
    if (previous) DeleteObject(previous);
    InvalidateRect(window, nullptr, TRUE);

    ComPtr<ICoreWebView2Controller2> controller;
    if (g_controller && SUCCEEDED(g_controller.As(&controller))) {
        const COREWEBVIEW2_COLOR color{255, static_cast<BYTE>(background >> 16),
                                       static_cast<BYTE>(background >> 8),
                                       static_cast<BYTE>(background)};
        controller->put_DefaultBackgroundColor(color);
    }
}

void CreateWebView(HWND window) {
    const std::wstring profile = LocalAppDataPath(MIRROR_APP_ID_W L"\\WebView2");

    const HRESULT started = CreateCoreWebView2EnvironmentWithOptions(
        nullptr, profile.c_str(), nullptr,
        Callback<ICoreWebView2CreateCoreWebView2EnvironmentCompletedHandler>(
            [window](HRESULT result, ICoreWebView2Environment* environment) -> HRESULT {
                if (FAILED(result) || !environment) return result;
                environment->CreateCoreWebView2Controller(
                    window,
                    Callback<ICoreWebView2CreateCoreWebView2ControllerCompletedHandler>(
                        [window](HRESULT inner, ICoreWebView2Controller* controller) -> HRESULT {
                            if (FAILED(inner) || !controller) return inner;
                            g_controller = controller;
                            g_controller->get_CoreWebView2(&g_webview);
                            if (!g_webview) return E_FAIL;

                            mirror::channel::Attach(g_controller.Get(), g_webview.Get());
                            ApplyTheme(window);
                            ApplySettings();
                            HookEvents();
                            ResizeWebView();

                            const std::wstring first =
                                g_pending_url.empty() ? std::wstring(MIRROR_URL_W) : g_pending_url;
                            g_pending_url.clear();
                            g_webview->Navigate(first.c_str());
                            return S_OK;
                        })
                        .Get());
                return S_OK;
            })
            .Get());

    if (FAILED(started)) {
        MessageBoxW(window,
                    L"This app needs the Microsoft Edge WebView2 runtime, which could not be "
                    L"started.\n\nInstall it from:\n"
                    L"https://developer.microsoft.com/microsoft-edge/webview2/\n\n"
                    L"Windows 11 includes it already.",
                    MIRROR_APP_NAME_W, MB_OK | MB_ICONERROR);
        PostQuitMessage(1);
    }
}

// ---------------------------------------------------------------------------------------------
// Window
// ---------------------------------------------------------------------------------------------

LRESULT CALLBACK WindowProc(HWND window, UINT message, WPARAM wparam, LPARAM lparam) {
    switch (message) {
        case WM_SIZE:
            ResizeWebView();
            return 0;

        case WM_SETTINGCHANGE:
            // The person switched Windows between light and dark.
            if (lparam && lstrcmpW(reinterpret_cast<LPCWSTR>(lparam), L"ImmersiveColorSet") == 0) {
                ApplyTheme(window);
            }
            break;

        case WM_GETMINMAXINFO: {
            auto* info = reinterpret_cast<MINMAXINFO*>(lparam);
            const UINT dpi = GetDpiForWindow(window) ? GetDpiForWindow(window) : 96;
            info->ptMinTrackSize.x = MulDiv(MIRROR_WINDOW_MIN_WIDTH, static_cast<int>(dpi), 96);
            info->ptMinTrackSize.y = MulDiv(MIRROR_WINDOW_MIN_HEIGHT, static_cast<int>(dpi), 96);
            return 0;
        }

        case WM_ACTIVATE:
            if (LOWORD(wparam) != WA_INACTIVE && g_webview) {
                g_controller->MoveFocus(COREWEBVIEW2_MOVE_FOCUS_REASON_PROGRAMMATIC);
            }
            return 0;

        // A second launch (a deep link) routes its URL here instead of opening a window.
        case WM_COPYDATA: {
            auto* payload = reinterpret_cast<COPYDATASTRUCT*>(lparam);
            if (payload && payload->dwData == kCopyDataNavigate && payload->lpData) {
                const std::wstring url(static_cast<const wchar_t*>(payload->lpData),
                                       payload->cbData / sizeof(wchar_t));
                FocusWindow();
                Navigate(url);
            }
            return TRUE;
        }

#if MIRROR_NOTIFICATIONS
        case kTrayCallback:
            if (LOWORD(lparam) == NIN_BALLOONUSERCLICK || LOWORD(lparam) == WM_LBUTTONUP) {
                FocusWindow();
            }
            return 0;
#endif

        case WM_CLOSE:
#if MIRROR_REMEMBER_WINDOW
            SaveGeometry(window);
#endif
            break;

        case mirror::channel::kPostedTask:
            mirror::channel::RunPosted(lparam);
            return 0;

        case WM_DESTROY:
#if MIRROR_NOTIFICATIONS
            RemoveTrayIcon();
#endif
            mirror::channel::Detach();
            g_webview.Reset();
            g_controller.Reset();
            PostQuitMessage(0);
            return 0;

        default:
            break;
    }
    return DefWindowProcW(window, message, wparam, lparam);
}

// The sizes in apps.json are logical units, the same ones CSS pixels are counted in, so
// they have to be scaled to the monitor the window lands on. Without this the minimum
// size (which is scaled, in WM_GETMINMAXINFO) quietly overrides an unscaled default on
// any display above 100%.
void ApplyDefaultSize(HWND window) {
    const UINT dpi = GetDpiForWindow(window) ? GetDpiForWindow(window) : 96;

    RECT wanted{0, 0, MulDiv(MIRROR_WINDOW_WIDTH, static_cast<int>(dpi), 96),
                MulDiv(MIRROR_WINDOW_HEIGHT, static_cast<int>(dpi), 96)};
    AdjustWindowRectExForDpi(&wanted, WS_OVERLAPPEDWINDOW, FALSE, 0, dpi);
    int width = wanted.right - wanted.left;
    int height = wanted.bottom - wanted.top;

    MONITORINFO monitor{};
    monitor.cbSize = sizeof(monitor);
    if (GetMonitorInfoW(MonitorFromWindow(window, MONITOR_DEFAULTTOPRIMARY), &monitor)) {
        const int available_width = monitor.rcWork.right - monitor.rcWork.left;
        const int available_height = monitor.rcWork.bottom - monitor.rcWork.top;
        // Never open bigger than the screen it opens on.
        const int width_cap = MulDiv(available_width, 92, 100);
        const int height_cap = MulDiv(available_height, 92, 100);
        if (width > width_cap) width = width_cap;
        if (height > height_cap) height = height_cap;
        const int x = monitor.rcWork.left + (available_width - width) / 2;
        const int y = monitor.rcWork.top + (available_height - height) / 2;
        SetWindowPos(window, nullptr, x, y, width, height, SWP_NOZORDER | SWP_NOACTIVATE);
        return;
    }
    SetWindowPos(window, nullptr, 0, 0, width, height,
                 SWP_NOZORDER | SWP_NOMOVE | SWP_NOACTIVATE);
}

// Hands a deep link to the window that is already running. True means "nothing left to do".
bool ForwardToRunningInstance(const std::wstring& url) {
    HWND existing = FindWindowW(kWindowClass, nullptr);
    if (!existing) return false;

    if (!url.empty()) {
        COPYDATASTRUCT payload{};
        payload.dwData = kCopyDataNavigate;
        payload.cbData = static_cast<DWORD>(url.size() * sizeof(wchar_t));
        payload.lpData = const_cast<wchar_t*>(url.c_str());
        SendMessageW(existing, WM_COPYDATA, 0, reinterpret_cast<LPARAM>(&payload));
    } else {
        if (IsIconic(existing)) ShowWindow(existing, SW_RESTORE);
        SetForegroundWindow(existing);
    }
    return true;
}

}  // namespace

// ---------------------------------------------------------------------------------------------

int APIENTRY wWinMain(HINSTANCE instance, HINSTANCE, LPWSTR, int) {
    SetProcessDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2);

    const std::wstring deep_link = UrlFromCommandLine();

    // One window per app: a second launch focuses the first and navigates it.
    HANDLE lock = CreateMutexW(nullptr, FALSE, L"Local\\NativeMirror." MIRROR_BUNDLE_ID_W);
    if (lock && GetLastError() == ERROR_ALREADY_EXISTS) {
        if (ForwardToRunningInstance(deep_link)) return 0;
    }

    if (FAILED(CoInitializeEx(nullptr, COINIT_APARTMENTTHREADED))) return 1;
    RegisterScheme();

    g_icon = static_cast<HICON>(LoadImageW(instance, L"MIRRORICON", IMAGE_ICON, 0, 0,
                                           LR_DEFAULTSIZE | LR_SHARED));

    WNDCLASSEXW window_class{};
    window_class.cbSize = sizeof(window_class);
    window_class.style = CS_HREDRAW | CS_VREDRAW;
    window_class.lpfnWndProc = WindowProc;
    window_class.hInstance = instance;
    window_class.hCursor = LoadCursorW(nullptr, IDC_ARROW);
    window_class.hIcon = g_icon;
    window_class.hIconSm = g_icon;
    window_class.hbrBackground = CreateSolidBrush(ColorOf(CurrentBackground()));
    window_class.lpszClassName = kWindowClass;
    if (!RegisterClassExW(&window_class)) return 1;

    // A remembered rectangle is in physical pixels and is used as it stands. Without one,
    // the window is created at any size and then sized properly for its own monitor.
    int x = CW_USEDEFAULT;
    int y = CW_USEDEFAULT;
    int width = CW_USEDEFAULT;
    int height = CW_USEDEFAULT;
    bool maximized = false;
    bool restored = false;

#if MIRROR_REMEMBER_WINDOW
    RECT saved{};
    if (LoadGeometry(&saved, &maximized)) {
        x = saved.left;
        y = saved.top;
        width = saved.right - saved.left;
        height = saved.bottom - saved.top;
        restored = true;
    }
#endif

    g_window = CreateWindowExW(0, kWindowClass, MIRROR_APP_NAME_W,
                               WS_OVERLAPPEDWINDOW, x, y, width, height,
                               nullptr, nullptr, instance, nullptr);
    if (!g_window) return 1;

    if (!restored) ApplyDefaultSize(g_window);
    ApplyTheme(g_window);
    // The extensions this build carries register their ops before the page can ask for them.
    mirror::channel::Start(g_window);
    if (!deep_link.empty()) g_pending_url = deep_link;
    CreateWebView(g_window);

    ShowWindow(g_window, maximized ? SW_SHOWMAXIMIZED : SW_SHOWNORMAL);
    UpdateWindow(g_window);

    MSG message{};
    while (GetMessageW(&message, nullptr, 0, 0)) {
        TranslateMessage(&message);
        DispatchMessageW(&message);
    }

    CoUninitialize();
    if (lock) CloseHandle(lock);
    return static_cast<int>(message.wParam);
}
