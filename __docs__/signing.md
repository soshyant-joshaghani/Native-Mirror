# Signing

An Android release has to be signed, and by a key that never changes. Android identifies
an installed app by its certificate: a build signed by a different key is a different app
to the device, and it refuses to install over the old one. Losing the key means every user
has to uninstall before they can get another update — there is no recovery, and no support
ticket that fixes it.

So the key is made once, by a person, on a machine they trust. ctrl keeps it in
[`safe/`](../safe/README.md), which git ignores, and records only its **public
fingerprint** in `__ctrl__/static/signers.json`, which is committed — a fingerprint is in every signed APK, so it is no secret, and having it in the
repo is how a later build can tell the right key from a wrong one.

```bat
__ctrl__\native-mirror-ctrl.bat keys init        make it, once
__ctrl__\native-mirror-ctrl.bat keys             what exists, and its fingerprint
__ctrl__\native-mirror-ctrl.bat build android    signed with it from then on
```

## The two keys

| key | signs | verified by | lives at |
|-----|-------|-------------|----------|
| `sideload` | the APK you hand out yourself, Myket, Bazaar | the device, forever | `safe/<app>-sideload.jks` |
| `play` | the AAB uploaded to Google Play | Play, which re-signs with its own key | `safe/<app>-play.jks` |

One keystore is enough to start: `sideload` is what `keys init` makes by default, and what
a release build reaches for. Add `play` when there is a Play listing
(`keys init --family play`), because Play App Signing wants an *upload* key it can
replace, which is not the key your sideloaded users already trust.

Both are PKCS12 keystores with a 4096-bit RSA key and a 10,000-day certificate, made by
`keytool`.

## `__ctrl__/.env`

Everything that must not be committed lives there, and
[`.env.example`](../__ctrl__/.env.example) lists every key with its comment. Copy it once:

```bat
copy __ctrl__\.env.example __ctrl__\.env
```

```bash
cp __ctrl__/.env.example __ctrl__/.env        # macOS, Linux
```

| Key | What it is |
|-----|-----------|
| `KEY_CERT_CN`, `_O`, `_OU`, `_L`, `_ST`, `_C` | the name inside the certificate. Permanent and public: it is in every APK the key signs. `C` is the two-letter ISO country code (`IR`), never a dialling code |
| `KEYSTORE_PASSWORD_SIDELOAD`, `KEYSTORE_PASSWORD_PLAY` | the keystore passwords. Set once, and a release build signs without stopping to ask |
| `KEY_PASSWORD_SIDELOAD`, `KEY_PASSWORD_PLAY` | only for an old JKS whose key password differs from the store's |
| `SIGN_KEY` | which key a release signs with when no `--key` is given. Default `sideload` |
| `KEYSTORE_SIDELOAD`, `KEY_ALIAS_SIDELOAD` (and `…_PLAY`) | a keystore kept somewhere else — see [sharing one key](#sharing-one-key-across-mirrors) |

The process environment wins over the file, so CI can pass the same keys in without
writing one. A blank value counts as not set: `keys init` then asks, and a build says what
it needs rather than signing with something unexpected.

Where a password goes, and where it does not:

- **Never on a command line.** Any process on the machine can read another's arguments.
  `keytool` is answered down a pipe; Gradle reads `.generated/signing.properties`, which
  ctrl writes just before the build and deletes in a `finally` the moment it ends.
- **Never in `mirror.properties`**, the config file Gradle keeps and prints.
- **Never in git.** `__ctrl__/.gitignore` drops `/.env`, `safe/.gitignore` drops
  everything but its README, and an `update` never writes to either.

## Making the key

```bat
__ctrl__\native-mirror-ctrl.bat keys init
__ctrl__\native-mirror-ctrl.bat keys init --family play
__ctrl__\native-mirror-ctrl.bat keys init --record-only     a keystore restored from backup
```

It refuses to overwrite a keystore that is already there — that is the one mistake with no
undo. `--record-only` is for the other case: the file exists (restored from a backup, or
an interrupted first run) but its fingerprint was never recorded.

Then **back it up**, before the first public release:

1. Copy the keystore to two offline, encrypted places, neither of them this machine.
2. Put the password in the password manager, and name a second person who has it.
3. Restore the copy on another machine and sign with it once, so you know the backup works.

## What a build signs with

`build android` resolves one key before it calls Gradle, in this order:

1. `dev`, or `--key debug` — the Android debug key, deliberately.
2. `--keystore <file> --key-alias <alias>` — that file, wherever it is.
3. `--key sideload` / `--key play` — that key. When its keystore is missing and somebody
   is at the keyboard, ctrl offers to make it right there; with no keyboard (CI, a pipe) it
   stops and prints the command.
4. Nothing given — the `SIGN_KEY` key if its keystore exists.
5. Otherwise the **debug key, with a warning**. The APK installs and runs, which is all a
   quick test needs; no store accepts it, and a phone holding a properly signed copy
   refuses to update to it.

Afterwards the build says what signed it and prints the certificate's SHA-256:

```text
  signed with the sideload key
  E:\...\safe\gamehub-sideload.jks   alias gamehub-sideload
  SHA-256  84:EB:45:BD:...
```

An APK is then put through `apksigner verify`, so an unsigned or half-signed artifact is
caught here rather than on a phone. The fingerprint is compared with `signers.json`: the
first release records it, and a later build signed by **any other key** is called out,
because that is the difference between an update and an app your users cannot install.

## Sharing one key across mirrors

Several mirrors can be the same signer — one company-wide sideload key for every app you
hand out. Point `.env` at it instead of `safe/`; a relative path is read from the mirror's
own root:

```ini
KEYSTORE_SIDELOAD=../__ctrl__/safe/android/foxg-sideload.jks
KEY_ALIAS_SIDELOAD=foxg-sideload
KEYSTORE_PASSWORD_SIDELOAD=…
```

The alias matters: it is the name of the entry *inside* that keystore, and ctrl would
otherwise look for `<app>-sideload`. `keytool -list -keystore <file>` says what is in
there.

This is only about who signs. Each app is still its own app on the device, because that is
`bundle_id`, not the key.

## App Links

`https://<host>/…` opens the app instead of the browser only once the site vouches for it,
and it vouches for a *certificate*. After a release build, ctrl prints the exact
`assetlinks.json` to serve, with the fingerprint of the key that just signed:

```text
  https://example.com/.well-known/assetlinks.json
```

A debug-signed build prints the debug key's fingerprint and says so — serving that file is
how a test build opens links on your own phone, and it is not what the release needs.
`keys fingerprint` prints one on its own, for Play or for a file you maintain by hand:

```bat
__ctrl__\native-mirror-ctrl.bat keys fingerprint
__ctrl__\native-mirror-ctrl.bat keys fingerprint --family debug
```

## The other platforms

| Platform | Signing | State |
|----------|---------|-------|
| Android | everything above | done |
| iOS | `--team <id>`, a provisioning profile in `ios/profiles/` | `codesign` is called by the iOS build; there is no `keys` equivalent yet |
| macOS | `--codesign "Developer ID Application: …"`, notarisation after | optional for local use |
| Windows | Authenticode, when there is a certificate to sign with | not wired |
| Linux | nothing to sign | — |

Apple's identities live in the login keychain rather than in a file, so they are reached
through `--team` and `--codesign` at build time. `safe/` is where their certificates and
profiles belong when they are files.
