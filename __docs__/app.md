# The app

One checkout of Native-Mirror mirrors one site. Everything about it lives in two files:

```text
__ctrl__/static/
├── app.json      what the app is          (edit this)
├── icon.png      1024x1024                (replace this)
└── icons/        derived from icon.png    (generated, git-ignored)
```

`static/.gitignore` keeps exactly `app.json` and `icon.png` and drops everything else, so
the generated icons never reach a commit.

## Setting it up

```bat
native-mirror-ctrl.bat setup https://example.com --name "Example"
```

Writes `app.json` with **every field written out explicitly**, defaults included. Nothing
is left implicit on purpose: the file is the documentation of what the build will be, and
a field you can see is a field you can change.

Re-running `setup` with no URL re-validates the file and regenerates the icons. Changing
the site later is `app set url=…`, or `setup <url> --force` to start over.

## The icon

**Replace `__ctrl__/static/icon.png` by hand** with a 1024×1024 PNG. That one file
becomes every platform's icon:

| Platform | Generated into `static/icons/` |
|----------|-------------------------------|
| `windows` | `app.ico` — 16, 24, 32, 48, 64, 128, 256 px in one file |
| `android` | `res/mipmap-*/` square, round, and the adaptive foreground at five densities, plus `drawable-*/ic_notification.png` |
| `linux` | `hicolor/<size>/apps/<id>.png` at eight sizes |
| `macos` | `AppIcon.iconset/` — ten entries, which `iconutil` turns into the `.icns` |
| `ios` | `Assets.xcassets/AppIcon.appiconset/` with its `Contents.json`; the 1024 marketing icon is flattened opaque, as the App Store requires |

They regenerate whenever `icon.png` is newer than them, so replacing the PNG is enough —
a build picks it up without `setup`. To look at what was made, or force a redraw:

```bat
native-mirror-ctrl.bat icons list
native-mirror-ctrl.bat icons build --force
native-mirror-ctrl.bat icons reset        # write the placeholder back
```

## Fields

Only `url` is truly required; everything else has a default, and `setup` fills them all in.

| Field | Type | Default | What it does |
|-------|------|---------|--------------|
| `id` | slug | first label of the host | Names `dist/<id>/`, the profile directory, the Windows registry key, the Linux desktop entry |
| `url` | URL | — | What the app opens. The one thing baked into the binary. Its origin (scheme, host, port) is the only one the [channel](./design.md#the-channel) answers and the only one offered camera, microphone and location. A release must be `https://` |
| `name` | string | from the host | Window title, launcher label, `CFBundleDisplayName` |
| `bundle_id` | reverse-DNS | host reversed + `.mirror` | `applicationId`, `CFBundleIdentifier` |
| `version` | semver | `0.1.0` | `versionName`, `CFBundleShortVersionString`, the `.exe` version resource |
| `version_code` | int | `1` | Android `versionCode`, iOS `CFBundleVersion`. Raise it for every store upload |
| `colors` | object | below | The app's colours in light and in dark mode — see [Colours](#colours) |
| `scheme` | slug | `id` | Custom URL scheme. On Windows this *is* the deep link |
| `user_agent_suffix` | string | `<Name>Mirror/<version>` | Appended to the webview's UA so your server can tell the app from the browser, followed by two products the build adds itself: `MirrorStore/<store>` (the store id such as `myket`, from `publish <store>` or `--store <store>`, or `direct` for a build made for no store) and `MirrorPlatform/<platform>` (`android`, `windows`, ...). A site reads them to show a Myket page in Myket and a different one in Steam. `""` leaves the UA alone and adds nothing |
| `deep_link_hosts` | list | the host, and its `www.` | Hosts whose `https://` links should open the app. Needs a file on your server — see [features.md](./features.md#deep-links) |
| `allow_hosts` | list | `[]` | Extra hosts that stay **inside** the app |
| `external_hosts` | list | `[]` | Hosts always pushed **out** to the browser, even on your own domain. Beats `allow_hosts` |
| `push` | bool | `false` | Native server push. The only switch that adds dependencies — see [features.md](./features.md#server-push) |
| `orientation` | `any`\|`portrait`\|`landscape` | `any` | Android and iOS only |
| `fullscreen` | bool | `false` | Mobile: hide the status bar. Desktop: ignored |
| `zoom` | bool | `false` | Pinch-zoom on mobile, `Ctrl` + wheel on desktop |
| `context_menu` | bool | `false` | Desktop right-click menu. Off makes the window feel like an app rather than a page |
| `devtools` | bool | `false` | `F12` / the inspector. Always on in `dev` regardless; a release build refuses `true` |
| `window` | object | below | Desktop window geometry, in logical units |
| *an extension's key* | object | — | The settings of an [extension](./design.md#extensions) this copy carries, under the key its manifest names in `config` (the installer kit reads `installer`). Usually set per store, in `stores.json`, rather than here. A release refuses any `http://` URL in it |

```jsonc
"window": {
  "width": 1280, "height": 860,     // first-run size, scaled to the monitor's DPI
  "min_width": 420, "min_height": 520,
  "remember": true                  // restore size and position on next launch
}
```

## Per store

A store's build can differ from `app.json`: its entry in [`stores.json`](../__ctrl__/static/stores.json) may carry
an `"app": {...}` whose fields replace `app.json`'s for that store's builds (a shallow merge: a field given there
replaces the whole field, `colors` or `window` included), and `"extensions": true` to compile in the copy's
extensions. `publish <store>` uses both, and so do `build` and `dev` with `--store <store>`. See
[publish.md](./publish.md#one-copy-several-sites).

## Telling the builds apart

`MirrorStore` is what a site should branch on. A store (`myket`, `caffebazaar`, `google-play`, `steam`, ...) does not let the app hand out downloads or links to other stores, so a site seeing a store id should show no download page, or at most a link to that store's own listing. `direct` means the build did not come from a store: it is the light version for phones the site's full app cannot run on, and a site may offer its downloads there (opened on `MirrorPlatform`, with a note that this is the light version). A build made before this existed carries neither product; read that as `direct` with an unknown platform. Herogram and Mazyar-Shop do exactly this (`config/mirror.rs`: `current_mirror()`, `in_store_mirror()`).

## Colours

Six colours: three for a device in light mode and three for dark mode. Every client follows the device
and changes with it while it runs; the page sees the same choice as `prefers-color-scheme`.

```jsonc
"colors": {
  "light": { "background": "#fafafa", "surface": "#ffffff", "primary": "#0ea5e9" },
  "dark":  { "background": "#09090b", "surface": "#18181b", "primary": "#0ea5e9" }
}
```

| Role | Where it shows |
|------|----------------|
| `background` | Behind the page: the window, the splash and launch screen, the offline page |
| `surface` | The system bars on Android and iOS, the title bar on Windows and macOS, the offline page's tile |
| `primary` | The loading line, the accent of native controls, the offline page's button and mark |

The icon's tile uses the dark `background` in both modes.

**Over `app.json`**, without editing it: `MIRROR_LIGHT_BACKGROUND`, `MIRROR_LIGHT_SURFACE`,
`MIRROR_LIGHT_PRIMARY`, `MIRROR_DARK_BACKGROUND`, `MIRROR_DARK_SURFACE`, `MIRROR_DARK_PRIMARY`, read from
the environment, then `__ctrl__/.env`, then — for a mirror inside a product, as `<product>/mirror/` — the
product's own `__ctrl__/.env`. So a product keeps its look beside its other settings.

On Linux the title bar is the desktop's own theme (light or dark); `surface` is not applied there.

**`allow_hosts` is the field people forget.** A checkout that redirects to a payment
gateway and back will leave the app for the browser — and lose the session — unless the
gateway's host is listed there. Same for an identity provider:

```bat
native-mirror-ctrl.bat app set allow_hosts=pay.example.net,id.example.net
```

## Changing fields

Edit `app.json` directly, or let ctrl do it — which validates the whole file before
writing, so a typo is caught now rather than inside a compiler:

```bat
native-mirror-ctrl.bat app                     show every resolved field
native-mirror-ctrl.bat app set version=0.2.0 version_code=2
native-mirror-ctrl.bat app set push=true
native-mirror-ctrl.bat app set external_hosts=blog.example.com
native-mirror-ctrl.bat app set user_agent_suffix=""
```

`window` is an object; edit that one in the file.

## One-off overrides

A build can point somewhere else without touching `app.json` — a staging host, usually:

```bat
native-mirror-ctrl.bat build android https://staging.example.com
native-mirror-ctrl.bat dev windows http://localhost:5173
native-mirror-ctrl.bat build windows --name "Example Beta" --version 0.2.0
native-mirror-ctrl.bat build android --set devtools=true
```

`--name`, `--version`, `--version-code` and `--bundle-id` have their own flags; `--set
key=value` reaches the rest. The banner says `[one-off URL, app.json unchanged]` so a
build is never quietly something other than what the file says.
