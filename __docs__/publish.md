# Publishing to a store

A mirror is what goes to a store: a window on the website that installs nothing. `publish` builds what one store takes,
signed with this mirror's own key, into `dist/<app>/<store>/<platform>/`. Uploading is done by hand in the store's console.

```bat
native-mirror-ctrl.bat publish myket
native-mirror-ctrl.bat publish google-play
native-mirror-ctrl.bat publish steam --platform windows
native-mirror-ctrl.bat publish microsoft-store
native-mirror-ctrl.bat publish myket --version 1.2.0 --version-code 10200 --bundle-id com.example.store
```

| Store | Builds | Android key |
|---|---|---|
| `myket`, `caffebazaar` | Android APK | `sideload` |
| `google-play` | Android AAB (targetSdk 36) | `play` |
| `samsung-galaxy`, `huawei-appgallery`, `amazon-appstore`, `xiaomi-getapps`, `aptoide`, `uptodown` | Android APK | `play` |
| `microsoft-store` | Windows MSIX | |
| `steam` | Windows `.exe`, Linux binary, macOS `.app` (the depot's contents) | |
| `itch` | Windows `.exe`, Linux binary, macOS `.dmg`, Android APK | `play` |
| `apple-store` | iOS `.ipa`, macOS `.app` | |

The table is [`__ctrl__/static/stores.json`](../__ctrl__/static/stores.json). A platform this OS cannot build is named
and skipped: iOS and macOS need a Mac, Linux needs Linux.

## Signing

Every mirror has its own keys and passwords, in its own `safe/` and `__ctrl__/.env` — see [signing.md](./signing.md).

```bat
native-mirror-ctrl.bat keys init --family sideload
native-mirror-ctrl.bat keys init --family play
```

`publish` never falls back to the debug key. `--debug-key` asks for it, to try a package on a phone before there is a key.

## The Microsoft Store

The package carries the identity Partner Center gives the app (Product identity). Put the three in `__ctrl__/.env`:

```ini
MSIX_IDENTITY_NAME=12345Company.App
MSIX_PUBLISHER=CN=00000000-0000-0000-0000-000000000000
MSIX_PUBLISHER_NAME=Company
```

The Store signs the package on upload. Installing it by hand first would need a certificate of your own.

## Apple

The `.ipa` and `.app` are built on a Mac with `--team` (and `--codesign` on macOS). App Store review may refuse an app
that only shows a website (guideline 4.2).
