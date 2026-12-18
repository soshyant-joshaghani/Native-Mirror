# Platforms

Facts live in [`__ctrl__/platforms.json`](../__ctrl__/platforms.json): which OSes can
build each client, what it produces, and whether it is `ready` or `untested`.

```bat
native-mirror-ctrl.bat list
native-mirror-ctrl.bat doctor            # every platform buildable on this OS
native-mirror-ctrl.bat doctor android    # one platform, with fixes for what is missing
```

`doctor` only reports. It installs nothing.

---

## `windows` — Win32 + WebView2

`windows/mirror.cpp`, C++17, plus the channel (`mirror_channel.cpp`) and a small JSON reader and writer
(`mirror_json.cpp`). `CreateWindowEx` makes the window;
`CreateCoreWebView2EnvironmentWithOptions` fills it with the Edge WebView2 that ships in
Windows 10 1803+ and every Windows 11.

**Needs:** MSVC build tools (`cl.exe`). Visual Studio or the standalone *Build Tools for
Visual Studio* with the C++ workload. ctrl finds them through `vswhere` and loads
`vcvars64.bat` itself, so no developer prompt is required.

**WebView2 SDK:** fetched by ctrl on first build into `__ctrl__/.cache/webview2/` — the
NuGet package is a zip, so there is no NuGet client involved. It links
`WebView2LoaderStatic.lib`, so the `.exe` is standalone: no loader DLL beside it.

**Produces:** `dist/<app>/windows/<Name>.exe`, around 310 KB, plus a `.pdb` in `dev`.
No installer. One file, double-clickable, copyable.

**Notes**
- The WebView2 *runtime* is a system component on Windows 11. On older Windows the app
  shows a dialog with the download link rather than failing silently.
- `dev` builds `/Od /Zi` with devtools and the console attached; `build` is `/O1 /GL`,
  `/SUBSYSTEM:WINDOWS`, no console.
- The profile (cookies, storage, service workers) lives in
  `%LOCALAPPDATA%\<app-id>\WebView2`.
- Window geometry is remembered in `HKCU\Software\<app-id>`.
- Third-party cookies: WebView2 has no switch that refuses them all. The shell sets tracking prevention to
  strict, the nearest it offers, which blocks known trackers' cookies and storage in other sites' frames; other
  third-party cookies still work. Camera, microphone and
  location are only ever offered to the build's own origin; any other origin's request is denied without a
  prompt.
- Common Controls 6 is in the manifest, so an extension can use `TaskDialog`.

---

## `android` — Activity + WebView

`android/app/src/main/java/app/nativemirror/shell/`, Java 17. One `Activity`, one `WebView`, a
`WebViewClient`, a `WebChromeClient`, and the [channel](./design.md#the-channel) with its extension interfaces.

**No AndroidX. No Kotlin. No Compose.** The only dependency is the Android framework
itself, which is why the APK is tens of kilobytes rather than megabytes. The theme is
`@android:style/Theme.Material.Light.NoActionBar` from the platform, and `Theme.Material.NoActionBar` in dark
mode (`res/values-night/`).

Turning `push` on is the one thing that changes this: it adds `firebase-messaging`, and
AndroidX with it. See [features.md](./features.md#server-push).

**Needs:** JDK 17+, Android SDK with platform 35 and build-tools. ctrl finds the SDK at
`ANDROID_HOME`/`ANDROID_SDK_ROOT`, `%LOCALAPPDATA%\Android\Sdk`, `~/Android/Sdk` or
`~/Library/Android/sdk`, and a JDK at `JAVA_HOME`, `~/Android/jdk-17`, or Android
Studio's bundled JBR — so a machine set up for any other Android work needs nothing new.
No NDK: there is no native code.

**Produces:** `dist/<app>/android/<Name>-<version>.apk`, and `.aab` with
`--format aab`. `build` signs a release with this mirror's own key — made once by
`keys init`, kept in `safe/`, passwords in `__ctrl__/.env` — and falls back to the debug
keystore with a loud warning while there is no key. An APK then goes through
`apksigner verify`, and a signature that is not the recorded one is called out. See
[signing.md](./signing.md). `dev` installs the debug build to the attached device or
running emulator over `adb` and streams its log.

A release APK measures **67 KB**: 25 entries, one 21 KB `classes.dex`, no `.so`, and
nothing named `androidx` or `kotlin` inside it.

**Notes**
- `minSdk 26`, `targetSdk 36` (what Google Play asks of an upload), compiled against the newest installed platform up
  to 37, with AGP 9.2.1 on Gradle 9.4.1. The Java package is fixed at
  `app.nativemirror.shell`; only `applicationId` changes per app, so the sources never
  need generating.
- `dev` with a `localhost` URL runs `adb reverse` for that port first, so a phone can
  reach a dev server on this machine.
- App Links need `assetlinks.json` on your server. `build` prints the exact JSON with
  the SHA-256 of whichever key it signed with, and says which key that was.
- The manifest declares camera, microphone and location permissions, because a web
  viewer cannot know in advance what the site will ask for. Nothing is granted up front —
  the user is prompted at the moment the page asks — but the permissions do appear on the
  Play listing. Drop the ones your site never uses from
  [`AndroidManifest.xml.tmpl`](../android/app/AndroidManifest.xml.tmpl).
- `allowBackup="false"`, and data-extraction rules that exclude everything: neither a cloud backup nor a
  device-to-device transfer carries the app's cookies or storage. Third-party cookies are off. Camera, microphone
  and location are granted to the build's own origin only.
- **Google's Maven repository is not served everywhere.** Where `dl.google.com` answers
  404 for every path, the build fails with
  `plugin [id: 'com.android.application', version: …] was not found` — which looks like a
  version problem and is not. `doctor android` checks the host and says so.

  Two separate things are going on, and they have different fixes.

  *The plugin marker.* The `plugins {}` DSL resolves an id through a marker module that
  lives only on Google's repository. `settings.gradle.kts` maps the `com.android.*` ids
  directly onto `com.android.tools.build:gradle` instead, so no marker is ever fetched.
  Nothing to configure — and on a machine that has built a Dioxus Android app, that
  artifact is usually already in `~/.gradle/caches`:

  ```text
  [ok  ] Gradle plugin  AGP 9.2.1, Gradle wrapper 9.4.1
                        already cached, so it would need no network: 9.0.0
                        use one with  NATIVE_MIRROR_AGP_VERSION=9.0.0
  ```

  Only versions this wrapper's Gradle can run and this build script's DSL matches are
  offered, so the suggestion will not trade one confusing failure for another.

  *Everything else AGP needs* — `aapt2`, the `com.android.tools:*` libraries — still has
  to be downloaded. That is what `--maven-mirror` is for. It is repeatable, mirrors are
  tried *before* `google()` and `mavenCentral()` (which stay in the list), and
  `NATIVE_MIRROR_MAVEN_MIRRORS` does the same for every build:

  ```bat
  native-mirror-ctrl.bat build android example --maven-mirror https://maven.myket.ir
  ```

  ctrl never adds one by itself. A mirror means taking Android build tooling from a third
  party rather than from Google, so the choice is yours.

---

## `linux` — GTK3 + WebKitGTK

`linux/mirror.c`, C11. A `GtkApplicationWindow` holding a `WebKitWebView`.

**Needs:** gcc or clang, pkg-config, and the dev packages:

```bash
sudo apt install build-essential pkg-config libgtk-3-dev libwebkit2gtk-4.1-dev
# Fedora: gcc pkgconf-pkg-config gtk3-devel webkit2gtk4.1-devel
# Arch:   base-devel gtk3 webkit2gtk-4.1
```

ctrl prefers `webkit2gtk-4.1` and falls back to `webkit2gtk-4.0` on older distributions.

**Produces:** `dist/<app>/linux/<app-id>` — one ELF binary, plus a `.desktop` file and
the icon sizes for `~/.local/share/icons`, so it can be installed by copy.

**Status: `untested`.** Compiled with gcc on Ubuntu under WSL against WebKitGTK 2.52 (`-Wall -Wextra`, no
warnings, a 43 KB binary), never run. Move it to `ready` in `platforms.json` once someone launches it.

Third-party cookies are off and a permission request (camera, microphone, location) is refused unless the view
shows the build's origin. The [channel](./design.md#the-channel) answers `hello` only: WebKitGTK hands the message
handler to every frame without saying which one sent a message, so a Linux build refuses to carry extensions.

---

## `macos` — NSWindow + WKWebView

`macos/mirror.m`, Objective-C. An `NSApplication` with one `NSWindow` and a `WKWebView`.
Objective-C rather than Swift because `clang` can build it directly into a `.app` bundle
with no Xcode project, no SwiftPM manifest and no toolchain pinning.

**Needs:** Xcode command line tools (`xcode-select --install`). Signing is optional for
local use; `--codesign "Developer ID Application: …"` signs and `--notarize` submits.

**Produces:** `dist/<app>/macos/<Name>.app`, and a `.dmg` with `--format dmg`.

**Status: `untested`.** Written, never compiled. That includes the channel and extension support in
`shared/apple/`, which macOS and iOS share.

---

## `ios` — UIViewController + WKWebView

`ios/mirror.m`, Objective-C, same shape as macOS over UIKit.

**Needs:** a Mac with Xcode. A booted simulator for `dev`; a signing identity and team id
for a device or the App Store.

**No Xcode project either.** `xcodebuild` would need one, so ctrl does not use
`xcodebuild`: `xcrun clang` compiles against the iOS SDK, `xcrun actool` compiles the
icon catalogue, and the `.app` is assembled as the directory it is. An `.ipa` is that
bundle, signed with `codesign` and zipped under `Payload/`.

**Produces:** `dist/<app>/ios/<Name>.app` for the simulator, `.ipa` with
`--format ipa` and `--team <id>`. Put a `.mobileprovision` in `ios/profiles/` and ctrl
embeds it.

**Status: `untested`.** Written, never compiled, the `shared/apple/` channel included.
