# Design

## What this is

Native-Mirror turns a URL into a native app, once per platform, as thinly as the platform
allows. The app is a window and a webview. There is no router, no state, no component
tree, no bridge API beyond the few things a webview cannot do for itself.

It exists because the alternative shells are all heavy. Electron ships Chromium. Tauri
ships a Rust runtime and a build system. Capacitor ships a JS layer. A WinUI or Compose
shell ships a UI framework whose only job is to hold one full-bleed webview. Every
platform already has a window API and a system webview, so a mirror needs nothing else.

## The one rule

**No UI framework.** A client may use only:

- the OS window/application API (`user32`, `android.app.Activity`, GTK, AppKit, UIKit)
- the OS webview (WebView2, `android.webkit`, WebKitGTK, WebKit)
- the OS facilities the feature set needs (shell open, notifications, file pickers)

If a feature needs a framework, the feature loses.

## One checkout, one app

A checkout of this kit mirrors one site. That is the whole configuration model, and it is
why `build android` takes no arguments: there is nothing to pick between.

Everything about the product lives in two files that sit next to each other:

```text
__ctrl__/static/app.json     what the app is      — edit
__ctrl__/static/icon.png     1024x1024            — replace
```

`setup` writes `app.json` with every field spelled out, defaults included, and derives
every platform's icons from `icon.png` into `static/icons/`. `static/.gitignore` keeps
the two source files and drops the rest, so the derived icons never reach a commit. See
[app.md](./app.md).

To mirror a second site, take a second copy of the kit. Multiplexing several products
through one checkout would mean a selector argument on every command, a directory level
under `dist/`, and an "is it configured for the right thing?" question before every
build — all to avoid copying a folder.

A build can still be pointed elsewhere for one run (`build android https://staging…`),
which overrides the URL and nothing else; the banner says so.

A **platform** is a client directory plus the facts about building it — which OSes can
build it, what it produces, whether it is ready. Declared in
[`__ctrl__/platforms.json`](../__ctrl__/platforms.json). See [platforms.md](./platforms.md).

## Config is baked in, not read at runtime

A built mirror has no settings file and no way to change its URL. ctrl renders the app's
config into each client's source language *before* invoking the compiler:

| Platform | Templates | Generated into |
|----------|-----------|----------------|
| `windows` | `mirror_config.h.tmpl`, `mirror.rc.tmpl` | `windows/.generated/` — header, resource script, `app.ico` |
| `android` | `app/AndroidManifest.xml.tmpl`, `app/mirror.xml.tmpl` | `android/app/.generated/` — manifest, resources, icons, `assets/offline.html`, `mirror.properties` |
| `linux` | `mirror_config.h.tmpl`, `mirror.desktop.tmpl` | `linux/.generated/` — header, `.desktop`, hicolor icons |
| `macos` | `mirror_config.h.tmpl`, `Info.plist.tmpl` | `macos/.generated/` — header, plist, `AppIcon.iconset` |
| `ios` | `mirror_config.h.tmpl`, `Info.plist.tmpl`, `entitlements.plist.tmpl` | `ios/.generated/` — header, plists, `Assets.xcassets` |

`build --render` writes all of it and stops before the compiler, so you can read exactly
what a build would bake in — on any platform, from any OS, with no toolchain installed.

Templates use `{{name}}` placeholders and are rendered by `lib/render.py` — about thirty
lines, no template engine. Every `.generated/` directory is a build artifact and is
git-ignored. The templates are the readable source of truth; nothing is hidden behind
code generation that you cannot open and read.

This is why the URL is an argument to `build` rather than a field someone edits: a binary
is only ever a mirror of one site.

## Why the config is a header and not a string patched into the binary

Baking by recompile keeps each client a plain, honest program. `windows/mirror.cpp` reads
`MIRROR_URL` as a compile-time constant; there is no resource section to patch, no
signature to break, and reading the source tells you exactly what the app will do.

## Directory map

```text
native-mirror/
├── __ctrl__/
│   ├── native-mirror-ctrl.bat     self-installing entry (Windows)
│   ├── native-mirror-ctrl.sh      self-installing entry (macOS, Linux)
│   ├── main.py                    argparse + REPL
│   ├── platforms.json             the platforms and their facts
│   ├── static/app.json            the app                      (in git)
│   ├── static/icon.png            1024x1024 source icon        (in git)
│   ├── static/signers.json        signing fingerprints, public (in git)
│   ├── static/icons/<platform>/   derived icons                (git-ignored)
│   ├── .env.example               every setting of .env, explained (in git)
│   ├── .env                       signing passwords            (git-ignored)
│   ├── lib/                       shell, render, config, env, toolchain, icons, signing
│   └── utils/<area>/cli.py        one module per command area
├── shared/offline.html.tmpl       the offline page every client shows
├── safe/                          keystores and certificates   (git-ignored)
├── dist/<app-id>/<platform>/      build output (git-ignored)
└── <platform>/                    one client, see the table in README
```

`__ctrl__` follows the same shape as `mazyar-shop/__ctrl__`: a `.bat`/`.sh` that finds or
installs Python, makes a `.venv`, installs `requirements.txt`, and hands off to `main.py`,
which is an argparse CLI that drops into a REPL when called with no arguments.

## Command grammar

Once, per product:

```bat
native-mirror-ctrl.bat setup https://example.com --name "Example"
```

Then, for as long as the product lives:

```text
<verb> <platform> [url]
```

```bat
native-mirror-ctrl.bat dev windows
native-mirror-ctrl.bat build android
native-mirror-ctrl.bat build all
```

The remaining areas are housekeeping: `app`, `status`, `doctor`, `icons`, `keys`,
`clean`, `list`. See [ctrl.md](./ctrl.md).

`keys` is the one that holds something irreplaceable. A release is signed by a key made
once and kept in `safe/`; the repo carries only its public fingerprint, so a build can
tell the right key from a wrong one without the repo ever holding a secret. See
[signing.md](./signing.md).

## What is and is not verified

Native-Mirror is developed on Windows. Honest status:

| Platform | Written | Config renders | Compiled |
|----------|---------|----------------|----------|
| `windows` | yes | yes | **yes** — MSVC 14.51 on Windows 11: a 216 KB `.exe` that opens the window, loads the page, remembers its geometry and registers its scheme |
| `android` | yes | yes | **yes** — AGP 8.7.3 + JDK 17, API 34: a **61 KB** release APK, 23 entries, one 12 KB `classes.dex`, and zero AndroidX, Kotlin or native libraries in it |
| `linux` | yes | yes | **no** — needs a Linux host |
| `macos` | yes | yes | **no** — needs a Mac |
| `ios` | yes | yes | **no** — needs a Mac with Xcode |

"Config renders" means `build <platform> --render` produces the manifests, plists,
resources and headers, and they parse — the plists through `plistlib`, the manifests as
XML, the offline page as a valid single-line C string literal. That is as far as checking
goes without the platform's compiler.

The APK's contents are the evidence for the claim at the top of this file. 61 KB, one
`classes.dex`, no `.so`, and nothing named `androidx` or `kotlin` anywhere inside — which
is what "no framework" means in practice, and roughly two orders of magnitude below a
Compose shell that would do the same job.

`platforms.json` marks linux, macos and ios `untested`. `build`/`dev` run them anyway,
with a warning, because the only way to move one to `ready` is for someone to build it on
that OS.

## A note on reaching Google's Maven repository

Gradle's `plugins {}` DSL resolves a plugin id by first fetching a tiny *plugin marker*
module, and AGP's marker exists only on `dl.google.com`. Where that host is not served,
the build dies with `plugin [id: 'com.android.application', version: …] was not found`,
which reads like a wrong version number and sends you looking in the wrong place.

[`android/settings.gradle.kts`](../android/settings.gradle.kts) sidesteps the marker
entirely: a `resolutionStrategy` maps every `com.android.*` plugin id straight onto
`com.android.tools.build:gradle`. That is how Gradle projects applied AGP before the
`plugins {}` DSL existed, and it is still what the Dioxus CLI does — which is why a
machine that has built a Dioxus Android app has the AGP *artifact* cached but not its
marker. `doctor android` lists the cached versions that this wrapper could use, and
`NATIVE_MIRROR_AGP_VERSION` picks one.

That fix removes the marker problem but not the rest: AGP's own dependencies, `aapt2`
among them, still have to come from somewhere. `--maven-mirror` prepends repositories for
that, and leaves `google()` in the list. It is off by default and deliberately not chosen
for you — a mirror means taking Android build tooling from a third party, which is the
repository owner's call.

