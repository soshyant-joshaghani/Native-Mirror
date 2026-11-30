# safe/

Keystores, certificates and provisioning profiles. Everything in this folder is ignored
by git except this file, and `update` never writes to it.

```text
safe/
├── <app>-sideload.jks      signs the APK you hand out           (keys init)
├── <app>-play.jks          the Play upload key    (keys init --family play)
└── ...                     Apple certificates and profiles, anything else that signs
```

`native-mirror-ctrl keys init` makes a keystore here and records only its public
fingerprint, in `__ctrl__/static/signers.json`. The passwords live in `__ctrl__/.env`,
which is not committed either. See [signing.md](../__docs__/signing.md).

Losing an Android keystore means never being able to update that app again: Android
identifies an installed app by its certificate, so every user would have to uninstall
first. Back it up somewhere other than this machine, put the password in the password
manager, and run the restore once before the first public release.
