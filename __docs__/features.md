# What the shell does

A mirror is thin, but it is not a bare webview. A naked webview breaks file uploads,
swallows `tel:` links, shows a grey void when the network drops, and opens the site's
links to other domains inside itself. These are the things a mirror has to handle, and
the list ends there.

Most of this is switchable in [`static/app.json`](./app.md).

## Matrix

| | `windows` | `android` | `linux` | `macos` | `ios` |
|---|---|---|---|---|---|
| Load URL, JS, DOM storage | yes | yes | yes | yes | yes |
| Cookies and logins persist across restarts | yes | yes | yes | yes | yes |
| Service worker (the site's own offline cache) | yes | yes | yes | yes | yes |
| Back navigation | `Alt+←`, mouse back | hardware/gesture back | `Alt+←` | `⌘[`, swipe | swipe |
| `<input type="file">` uploads | native | `onShowFileChooser` | native | native | native |
| Camera / microphone | prompt | runtime permission + grant | prompt | usage strings | usage strings |
| Geolocation | prompt | runtime permission + grant | prompt | usage strings | usage strings |
| Links to other hosts open in the real browser | yes | yes | yes | yes | yes |
| `tel:` `mailto:` `sms:` `intent:` handed to the OS | yes | yes | yes | yes | yes |
| Offline page with Retry | yes | yes | yes | yes | yes |
| Custom user-agent suffix | yes | yes | yes | yes | yes |
| Window size and position remembered | registry | n/a | no | `NSWindow` autosave | n/a |
| Page `Notification` → OS notification | yes | **no** | yes | **no** | **no** |
| Deep links into the app | custom scheme | App Links | no | Universal Links | Universal Links |
| Server push | web push | FCM, opt-in | no | APNs, opt-in | APNs, opt-in |

## The parts with real caveats

### Offline caching

There is no native asset cache, on purpose. Every one of these webviews is a modern
engine with a working **service worker** and persistent storage, so the site's own
service worker is the cache — it is the one the site author controls, it updates with the
site, and duplicating it natively would only make the app serve stale files the server has
already replaced.

What the shell contributes is the part a page cannot do for itself:

- a **persistent profile directory** per app, so storage and logins survive restarts
  (`%LOCALAPPDATA%\<id>`, Android app data, `~/.local/share/<id>`, the app container)
- a **native offline page** with a Retry button, shown when navigation fails outright —
  the case where the service worker has nothing to serve and the user would otherwise see
  a blank window

If the site has no service worker, the mirror is online-only. That is a property of the
site, not of the shell.

### Page notifications

`new Notification(...)` from page JS reaches the OS on Windows (a tray balloon through
`Shell_NotifyIconW`) and on Linux (a `GNotification` through the desktop's own notifier).

It cannot on the others, and no amount of shell code changes that: **Android's `WebView`
does not implement the Notification API at all**, and **`WKWebView` does not expose it on
macOS or iOS**. Those three platforms can only be notified by the native push paths below.

### Deep links

Making `https://example.com/anything` open the app instead of the browser needs a file
on your web server, because the OS verifies that the site vouches for the app:

- **Android** — `https://<host>/.well-known/assetlinks.json` carrying the SHA-256 of the
  signing certificate. `build android` prints the exact JSON for the key it signed with;
  that key is the one from `keys init` ([signing.md](./signing.md)), and a debug-signed
  build prints the debug fingerprint instead and says so.
- **macOS, iOS** — `https://<host>/.well-known/apple-app-site-association` carrying the
  team id and bundle id.
- **Windows** has no equivalent for an unpackaged app. The shell instead registers a
  custom scheme (`example://…`) under `HKCU\Software\Classes` on first run, and
  navigates when launched with a URL argument.
- **Linux** has no system-wide http(s) claiming for a single app. Not supported.

Without those files the app still builds and runs; links simply open in the browser.

### Server push

Opt-in per app (`"push": true`) because it is the one feature that cannot be
self-contained — each platform's push goes through that vendor's service, with your own
account:

- **Android** — Firebase Cloud Messaging. Turning it on is the only thing that adds
  dependencies to the Android client (`firebase-messaging`, and with it AndroidX). You
  must drop your own `google-services.json` into `__ctrl__/static/`, beside the icon;
  `build` stops
  with instructions if `push` is on and that file is missing.
- **iOS, macOS** — APNs. The shell registers for remote notifications and forwards the
  token to the page as `window.mirrorPushToken`; the entitlement and certificate are
  yours to add in Xcode.
- **Windows** — nothing extra. WebView2 carries the Push API itself, so a site with a
  service worker and a VAPID key already works; notifications surface through the tray
  bridge above.
- **Linux** — not supported.

With `"push": false` (the default) none of this is compiled in, and the Android APK stays
free of AndroidX.
