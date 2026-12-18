# ctrl

```bat
__ctrl__\native-mirror-ctrl.bat <command>
__ctrl__/native-mirror-ctrl.sh  <command>      # macOS, Linux
```

The first run finds or installs Python, makes `__ctrl__/.venv`, and installs
`requirements.txt` (just Pillow, for the icons). With no command it opens a prompt.

## setup

```text
setup [url] [--name N] [--force] [--reset-icon]
```

Run once per product. Writes [`__ctrl__/static/app.json`](./app.md), derives every
platform's icons from `__ctrl__/static/icon.png`, and reports what this machine can
build.

```bat
native-mirror-ctrl.bat setup https://example.com --name "Example"
native-mirror-ctrl.bat setup                      re-validate and regenerate icons
native-mirror-ctrl.bat setup <url> --force        start over with a different site
```

Without `--force` it refuses to overwrite a configured app, and points at `app set url=…`
instead. `--reset-icon` puts the placeholder PNG back.

## build, dev

```text
build <platform|all> [url] [options]
dev   <platform>     [url] [options]
```

Neither needs to be told what it is building — that is `app.json`. `build` produces an
artifact in `dist/<app-id>/<platform>/`; `all` means every platform this OS can build,
skipping rather than failing the others. `dev` builds with the inspector on and launches:
the desktop app here, an `adb install` and start on Android, a `simctl` install and
launch on iOS. With a `localhost` URL, `dev android` runs `adb reverse` for that port
first, so a phone can reach a dev server on this machine.

```bat
native-mirror-ctrl.bat dev windows
native-mirror-ctrl.bat build android --format aab
native-mirror-ctrl.bat build all
native-mirror-ctrl.bat build android https://staging.example.com
```

| Option | Applies to | What it does |
|--------|-----------|--------------|
| `--format <fmt>` | all | Artifact format. See `list` for each platform's |
| `--render` | all | Write the generated config and stop — no compiler, no network. Works for any platform from any OS |
| `--keep` | all | Do not wipe `.generated/` first |
| `--name`, `--version`, `--version-code`, `--bundle-id` | all | Override one field for this run |
| `--set KEY=VALUE` | all | Override any other field, repeatable |
| `--store <id>` | all | Build one store's variant from [`stores.json`](./publish.md#one-copy-several-sites): its `app` fields, its extensions when it says `"extensions": true`, and its id in `hello` and the user agent. A release build still refuses `devtools` and any `http://` URL |
| `--key <id>` | android | Which signing key: `sideload`, `play`, or `debug`. Default: the key `SIGN_KEY` names once it exists, else the debug key with a warning. See [signing.md](./signing.md) |
| `--keystore`, `--key-alias`, `--keystore-pass` | android | A keystore file outright, instead of one from `safe/`. The password normally comes from `__ctrl__/.env` |
| `--maven-mirror URL` | android | A Maven repository to try before Google's, repeatable. For machines that cannot reach `dl.google.com` |
| `--team`, `--codesign` | ios, macos | Apple team id / signing identity |
| `--device <id>` | android, ios | Which device, serial or simulator. Default: the only one attached |

`--render` is the one to reach for when something looks wrong. It shows exactly what is
about to be baked in, with no toolchain installed:

```bat
native-mirror-ctrl.bat build ios --render
type ios\.generated\Info.plist
```

A release (`build`, `publish`) refuses `"devtools": true` and an `http://` URL, in `url` or in an extension's
settings; `dev` allows both, for a server on this machine.

## publish

```text
publish <store> [url] [options]
```

Builds what one store takes, with that store's `app` fields and extensions, into
`dist/<app>/<store>/<platform>/`. See [publish.md](./publish.md).

## app

```bat
native-mirror-ctrl.bat app                     every resolved field, defaults filled in
native-mirror-ctrl.bat app set KEY=VALUE ...   change one or more fields
native-mirror-ctrl.bat app path                print the path of app.json
```

`app set` validates the whole file before writing, so a bad colour or an unknown field is
refused rather than stored. See [app.md](./app.md).

## status, list, doctor

```bat
native-mirror-ctrl.bat status            what this kit is configured to build
native-mirror-ctrl.bat list              platforms, formats, and what this OS can build
native-mirror-ctrl.bat doctor            every platform
native-mirror-ctrl.bat doctor android    one, in detail
```

`doctor` reports and never installs; each failing line carries the command that fixes it.
For Android it also says whether `dl.google.com` is reachable and which cached Android
Gradle plugin versions could be used offline, because when that host is blocked Gradle's
own error looks like a wrong version number.

## icons

```bat
native-mirror-ctrl.bat icons             what has been generated, and whether it is current
native-mirror-ctrl.bat icons build [--platform P] [--force]
native-mirror-ctrl.bat icons reset [--force]
```

`setup` does this already, and a build regenerates its own platform's icons when they are
older than `icon.png` — so this is for inspecting the results or forcing a redraw.
`reset` writes the placeholder `icon.png` back.

## keys

```bat
native-mirror-ctrl.bat keys                        what exists, and its fingerprint
native-mirror-ctrl.bat keys init                   make the sideload key, once
native-mirror-ctrl.bat keys init --family play     the Play upload key
native-mirror-ctrl.bat keys init --record-only     a keystore restored from a backup
native-mirror-ctrl.bat keys fingerprint            SHA-256, for Play or assetlinks.json
native-mirror-ctrl.bat keys path                   where the keystore lives
```

The Android signing keys. One is made here, with `keytool`, and then never changes:
Android identifies an installed app by its certificate, so a different key is a different
app to the device. The keystore lands in `safe/` (git ignores it), only its public
fingerprint is recorded — in `__ctrl__/static/signers.json`, which **is** committed — and
passwords plus the certificate's fields come from `__ctrl__/.env`, copied once from
[`.env.example`](../__ctrl__/.env.example).

`keys init` refuses to overwrite a keystore that is already there. From then on
`build android` signs with it, prints the fingerprint, puts the APK through
`apksigner verify`, and says so loudly if some other key signed. Without a key a release
is signed with the debug key and warned about: it installs and runs, and no store takes it.

Everything about this, including sharing one key across several mirrors and what the other
platforms do, is in [signing.md](./signing.md).

## update

```bat
native-mirror-ctrl.bat update --check      what would change, touching nothing
native-mirror-ctrl.bat update              do it
native-mirror-ctrl.bat update --ref v1.2   a branch or tag instead of master
native-mirror-ctrl.bat update --force      take upstream's copy of files you changed
```

Pulls the kit's own source from
[github.com/soshyant-joshaghani/Native-Mirror](https://github.com/soshyant-joshaghani/Native-Mirror)
and replaces everything **except** what is yours:

| Kept, always | Why |
|--------------|-----|
| `__ctrl__/static/app.json`, `icon.png` | the two files that make this copy *your* app |
| `__ctrl__/static/icons/` | derived from your icon |
| `__ctrl__/static/signers.json` | the fingerprints of *your* signing keys |
| `__ctrl__/static/stores.json` | *your* stores, and how each one's build differs |
| `extensions/` | *your* native code (the installer kit, say): never read, written or deleted |
| `__ctrl__/.env` | your signing passwords — `.env.example` is the kit's copy |
| `dist/` | your artifacts |
| `safe/` | keystores and certificates — never worth the risk |
| `*/.generated/`, `.venv`, `.cache` | regenerated anyway |
| `android/app/google-services.json`, `local.properties`, `ios/profiles/` | yours |

It is deliberately cautious:

- A kit file **you** changed is detected (by comparing against `kit.lock.json`, not just
  against upstream) and stops the update until `--force`.
- Anything overwritten is copied to `__ctrl__/.update-backup/<timestamp>/` first.
- Files are only ever **deleted** if a previous update installed them and upstream has
  since dropped them. A file that was never in the lock is never removed — so local
  additions survive.
- Line endings are normalised before comparing, so a CRLF checkout does not report every
  text file in the kit as modified.

`kit.lock.json` records the repo, ref, commit and the hash of every installed file.
Commit it: it is how the next update tells your edits from upstream's.

## clean

```bat
native-mirror-ctrl.bat clean                      every .generated/
native-mirror-ctrl.bat clean android              one platform's
native-mirror-ctrl.bat clean all --dist           and this app's artifacts
native-mirror-ctrl.bat clean all --dist --icons --cache --backups
```

| Flag | Also removes |
|------|--------------|
| `--dist` | this app's built artifacts |
| `--icons` | `static/icons/` — `setup` regenerates them |
| `--cache` | the downloaded SDKs, fetched again on the next build |
| `--backups` | `__ctrl__/.update-backup/` — the copies `update` keeps of files it replaced |

Backups are never swept without `--backups`: they are the safety net for
`update --force`. A plain `clean` says how many sets are sitting there instead.

Build output only. Sources, `app.json` and `icon.png` are never touched.

## Where things end up

| Path | What | In git |
|------|------|--------|
| `__ctrl__/static/app.json` | the app | **yes** |
| `__ctrl__/static/icon.png` | your icon | **yes** |
| `__ctrl__/static/signers.json` | the public fingerprints of your signing keys | **yes** |
| `__ctrl__/static/stores.json` | the stores, and each one's `app` fields and extensions | **yes** |
| `extensions/<platform>/` | the copy's own native code, if any | **yes** |
| `__ctrl__/static/icons/` | derived per-platform icons | no |
| `__ctrl__/.env` | signing passwords and certificate fields | no |
| `__ctrl__/.env.example` | every key in that file, explained | **yes** |
| `dist/<app>/<platform>/` | the artifacts | no |
| `<platform>/.generated/` | rendered config, manifests, the build's throwaway `signing.properties` | no |
| `__ctrl__/.cache/` | the WebView2 SDK | no |
| `__ctrl__/.venv/` | ctrl's own Python | no |
| `safe/` | keystores and certificates | no |

Every client and `__ctrl__` carries its own `.gitignore`, rather than one long list at
the root. Anything named after a build directory is anchored with a leading slash:
unanchored, `build/` means "any directory called build, at any depth", which once
swallowed `__ctrl__/utils/build/` — the CLI's own source.

## Adding a platform

1. Add an entry to [`platforms.json`](../__ctrl__/platforms.json) with `dir`, `hosts`,
   `formats` and `status: "planned"`.
2. Write the client in `<dir>/`, plus a `mirror_config.h.tmpl` (or whatever its language
   reads) using the `{{...}}` values from `utils/build/common.py:base_values`.
3. Teach `lib/icons.py:generate` that platform's icon layout.
4. Add `utils/build/<id>.py` with `build`, `dev`, `clean` and `doctor`, and register it
   in `MODULES` in `utils/build/cli.py`.

`base_values` is the contract: anything an existing client bakes in is already there.
