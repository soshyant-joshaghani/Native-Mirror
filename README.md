# Native-Mirror

A website, mirrored as a native app. One slim shell per platform, each a native window
hosting that platform's own webview, pointed at a URL baked in at build time.

**Why "native"?** No UI framework anywhere. No Compose, no WinUI, no Electron, no Tauri,
no React Native, no Flutter. Each client is the platform's own window API plus the
platform's own webview, in the platform's own language. That is the whole app.

```text
native-mirror/
├── __ctrl__/            the CLI
│   ├── static/          app.json + icon.png — the two things you edit
│   └── .env             signing passwords, from .env.example (never committed)
├── __docs__/            design, app config, platform notes, signing, feature matrix
├── safe/                the signing keystores (git ignores it)
├── shared/              the offline page, used by all five clients; apple/ is the macOS and iOS channel
├── extensions/          your own native code, if any (update never touches it)
├── windows/             Win32 + WebView2          (C++)
├── android/             Activity + WebView        (Java)
├── linux/               GTK3 + WebKitGTK          (C)
├── macos/               NSWindow + WKWebView      (Objective-C)
└── ios/                 UIViewController + WKWebView (Objective-C)
```

## Set it up once

One checkout mirrors one site. Tell it which:

```bat
__ctrl__\native-mirror-ctrl.bat setup https://example.com --name "Example"
```

That writes [`__ctrl__/static/app.json`](./__ctrl__/static/app.json) with every field
written out, and derives every platform's icons from `__ctrl__/static/icon.png`.

**Replace `__ctrl__/static/icon.png` with your own 1024×1024 PNG**, then run `setup`
again to regenerate the icons — the `.ico`, the Android mipmaps and adaptive layers, the
freedesktop sizes, the macOS `.iconset`, the iOS asset catalogue.

## Then build

```bat
__ctrl__\native-mirror-ctrl.bat dev windows
__ctrl__\native-mirror-ctrl.bat build android
__ctrl__\native-mirror-ctrl.bat build android --format aab
__ctrl__\native-mirror-ctrl.bat build all
```

Nothing is installed without asking. `doctor` says what a platform needs and what is
missing here:

```bat
__ctrl__\native-mirror-ctrl.bat doctor
__ctrl__\native-mirror-ctrl.bat doctor android
```

Change anything afterwards by editing `app.json`, or:

```bat
__ctrl__\native-mirror-ctrl.bat app
__ctrl__\native-mirror-ctrl.bat app set version=0.2.0 version_code=2
__ctrl__\native-mirror-ctrl.bat app set allow_hosts=pay.example.net
```

## Sign the Android release

A release APK has to be signed, and by a key that never changes: Android knows an
installed app by its certificate. Make that key once, here, and every build from then on
uses it.

```bat
copy __ctrl__\.env.example __ctrl__\.env          passwords and certificate fields
__ctrl__\native-mirror-ctrl.bat keys init          makes safe\<app>-sideload.jks
__ctrl__\native-mirror-ctrl.bat keys               what exists, and its fingerprint
```

The keystore stays in [`safe/`](./safe/README.md), which git never sees, and so does
`__ctrl__/.env`. What *is* committed is `__ctrl__/static/signers.json`: the certificate's
public SHA-256, which every signed APK carries anyway — so a later build can tell the right
key from a wrong one. Without a key, a release is signed with the debug key and warned
about: it installs and runs, and no store accepts it. Details, including sharing one key
across several mirrors: [signing.md](./__docs__/signing.md).

## Keeping it current

The kit lives at **https://github.com/soshyant-joshaghani/Native-Mirror**. A copy of it —
a project's `mirror/` folder, say — pulls later versions down without losing its own
configuration:

```bat
__ctrl__\native-mirror-ctrl.bat update --check     what would change
__ctrl__\native-mirror-ctrl.bat update             do it
```

`static/app.json`, `static/icon.png`, `static/signers.json` and `static/stores.json` are yours: an update
never writes to them. Nor does it touch `extensions/`, `dist/`, `safe/`, or anything generated. A kit file you edited yourself
stops the update until you pass `--force`, and whatever gets replaced is copied into
`__ctrl__/.update-backup/` first. The version a copy is on is recorded in
`kit.lock.json`, which is worth committing.

No git needed: GitHub serves any branch or tag as a tarball, which is all `update` uses.

## Clients

| Platform | Window | Webview | Language | Built with | Artifact |
|----------|--------|---------|----------|-----------|----------|
| `windows` | Win32 `CreateWindowEx` | WebView2 (Edge) | C++17 | MSVC `cl.exe` | `.exe`, ~306 KB |
| `android` | one `Activity` | `android.webkit.WebView` | Java 17 | Gradle + AGP | `.apk` ~67 KB / `.aab` |
| `linux` | GTK3 `GtkWindow` | WebKitGTK 4.1 | C11 | gcc + pkg-config | ELF binary |
| `macos` | `NSWindow` | `WKWebView` | Objective-C | clang | `.app`, `.dmg` |
| `ios` | `UIViewController` | `WKWebView` | Objective-C | clang + codesign | `.app`, `.ipa` |

No client links a UI toolkit beyond the OS itself. The Android client pulls in **no
AndroidX and no Kotlin** unless you turn push on — the release APK is 67 KB with one
21 KB `classes.dex` and no native libraries.

## Native code of your own

The page can ask the shell for things a webview cannot do, over a small JSON [channel](./__docs__/design.md#the-channel)
that only the main frame at the build's own origin can use. The kit answers `hello` itself; anything more comes
from an [extension](./__docs__/design.md#extensions) a copy puts in `extensions/<platform>/` — the
[installer kit](https://github.com/soshyant-joshaghani/Native-Mirror-Installer) is one — and it is compiled only
into the stores whose [`stores.json`](./__docs__/publish.md#one-copy-several-sites) entry says
`"extensions": true`. A store entry can also change `app.json` fields for its own builds (`"app": {...}`), so one
copy can mirror a different domain per store.

Windows and Android carry the channel and extensions, run-tested. Linux answers `hello` only and refuses
extensions. macOS and iOS have it written and never compiled.

A release refuses `"devtools": true` and any `http://` URL. Android keeps the app's data out of every backup,
every client keeps camera, microphone and location to the build's own origin, and third-party cookies are off
(on Windows, as far as WebView2 allows: known trackers only).

## Where to read next

| Doc | What it covers |
|-----|----------------|
| [design.md](./__docs__/design.md) | The shape of the project and why it is shaped that way |
| [ctrl.md](./__docs__/ctrl.md) | Every command |
| [app.md](./__docs__/app.md) | `static/app.json`: every field, and the icon |
| [platforms.md](./__docs__/platforms.md) | Per-platform toolchain, prerequisites, limits |
| [signing.md](./__docs__/signing.md) | The signing keys, `__ctrl__/.env`, what a build signs with |
| [publish.md](./__docs__/publish.md) | `publish <store>`: what each store takes, and the Microsoft Store package |
| [features.md](./__docs__/features.md) | What the shell does, per platform, and what needs your own config |
