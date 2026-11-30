"""`keys`: the Android signing keys this mirror releases with.

    native-mirror-ctrl keys                       what exists, and its fingerprint
    native-mirror-ctrl keys init                  make the sideload key (once, here)
    native-mirror-ctrl keys init --family play     the Play upload key
    native-mirror-ctrl keys init --record-only     a keystore restored from a backup
    native-mirror-ctrl keys fingerprint            SHA-256, for Play or assetlinks.json

The keystore lands in `safe/` and never leaves this machine; the certificate's public
fingerprint is recorded in `__ctrl__/static/signers.json`, which is committed. Passwords
and the certificate's fields come from `__ctrl__/.env` - see `.env.example`.
"""

from __future__ import annotations

import argparse

from lib import signing
from lib.config import build_app, load_app_file
from lib.env import ENV_FILE, EXAMPLE_FILE
from lib.shell import CTRL_NAME, die, echo


def _app_id() -> str:
    return build_app(load_app_file()).id


def cmd_status(_: argparse.Namespace) -> int:
    app_id = _app_id()
    default = signing.default_key_id()
    echo("")
    echo(f"  signing keys for {app_id}")
    echo("")
    echo(f"  {'key':<10} {'state':<14} {'password':<12} keystore")
    echo(f"  {'-' * 10} {'-' * 14} {'-' * 12} {'-' * 44}")
    for key_id in signing.KEY_IDS:
        keystore = signing.keystore_path(app_id, key_id)
        known = signing.recorded_fingerprint(key_id)
        if keystore.is_file():
            state = "ready" if known else "not recorded"
        else:
            state = "keystore gone" if known else "not made"
        password = "set" if signing.store_password(key_id) else "-"
        mark = " *" if key_id == default else ""
        echo(f"  {key_id + mark:<10} {state:<14} {password:<12} {keystore}")
    echo("")
    for key_id in signing.KEY_IDS:
        known = signing.recorded_fingerprint(key_id)
        if known:
            entry = signing.recorded(key_id)
            echo(f"  {key_id} SHA-256  {known}")
            echo(f"  {'':<8} alias    {entry.get('alias', '?')}  "
                 f"(recorded {entry.get('recorded', '?')})")
    echo("")
    echo("  * the key a release signs with when no --key is given (SIGN_KEY in .env)")
    if not ENV_FILE.is_file():
        echo(f"  no {ENV_FILE.name} yet: copy {EXAMPLE_FILE.name} to it and fill it in")
    echo(f"  make one:  {CTRL_NAME} keys init --family {default}")
    echo("")
    return 0


def cmd_init(args: argparse.Namespace) -> int:
    app_id = _app_id()
    key_id = signing.check_key_id(args.family)
    keystore = signing.keystore_path(app_id, key_id)

    if args.record_only:
        if not keystore.is_file():
            raise die(f"no keystore at {keystore}")
    elif keystore.is_file():
        raise die(
            f"{keystore} already exists; refusing to overwrite a signing key.\n"
            f"       Only record its fingerprint:  {CTRL_NAME} keys init "
            f"--family {key_id} --record-only"
        )
    else:
        signing.create_keystore(app_id, key_id)

    fingerprint = signing.record_existing(app_id, key_id)
    echo("")
    echo(f"  {key_id}: SHA-256 {fingerprint}")
    echo(f"  recorded in {signing.SIGNERS_FILE}")
    echo("")
    echo(signing.BACKUP_NOTES)
    echo("")
    if not signing.store_password(key_id):
        echo(f"  put the password in {ENV_FILE} as {signing.password_var(key_id)},")
        echo("  or every release build will stop to ask for it.")
        echo("")
    echo(f"  next:  {CTRL_NAME} build android      signed with this key from now on")
    echo("")
    return 0


def cmd_fingerprint(args: argparse.Namespace) -> int:
    app_id = _app_id()
    if args.family == "debug":
        fingerprint = signing.debug_fingerprint()
        if not fingerprint:
            raise die(
                f"no debug keystore at {signing.DEBUG_KEYSTORE} "
                f"(build any debug app once, or run `{CTRL_NAME} dev android`)"
            )
        echo(fingerprint)
        return 0

    key_id = signing.check_key_id(args.family)
    keystore = signing.keystore_path(app_id, key_id)
    fingerprint = signing.certificate_fingerprint(
        keystore, signing.alias_for(app_id, key_id), signing.store_password(key_id)
    ) or signing.recorded_fingerprint(key_id)
    if not fingerprint:
        raise die(
            f"no {key_id} fingerprint: {keystore} is missing or could not be read.\n"
            f"       Make the key:  {CTRL_NAME} keys init --family {key_id}"
        )
    echo(fingerprint)
    return 0


def cmd_path(args: argparse.Namespace) -> int:
    echo(str(signing.keystore_path(_app_id(), signing.check_key_id(args.family))))
    return 0


def build_keys_subparser(sub: argparse._SubParsersAction) -> None:
    parser = sub.add_parser(
        "keys",
        help="the Android signing keys (make, record, fingerprint)",
        description=(
            "A release has to be signed by a key that never changes. It is made once, "
            "here, into safe/; only its public fingerprint is committed, in "
            "static/signers.json. Passwords come from __ctrl__/.env."
        ),
        epilog=(
            f"  {CTRL_NAME} keys\n"
            f"  {CTRL_NAME} keys init\n"
            f"  {CTRL_NAME} keys init --family play\n"
            f"  {CTRL_NAME} keys init --record-only       a keystore from a backup\n"
            f"  {CTRL_NAME} keys fingerprint              for Play, or assetlinks.json\n"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    inner = parser.add_subparsers(dest="keys_command")

    entry = inner.add_parser("show", help="what exists, and its fingerprint")
    entry.set_defaults(func=cmd_status)

    entry = inner.add_parser("init", help="make a signing key (or record an existing one)")
    entry.add_argument(
        "--family",
        default="sideload",
        help="sideload (the APK you hand out) or play (the AAB you upload). Default: sideload",
    )
    entry.add_argument(
        "--record-only",
        action="store_true",
        help="do not make a key: read the keystore that is already there and record it",
    )
    entry.set_defaults(func=cmd_init)

    entry = inner.add_parser("fingerprint", help="print one key's SHA-256")
    entry.add_argument("--family", default="sideload", help="sideload, play, or debug")
    entry.set_defaults(func=cmd_fingerprint)

    entry = inner.add_parser("path", help="print where a keystore lives")
    entry.add_argument("--family", default="sideload", help="sideload or play")
    entry.set_defaults(func=cmd_path)

    parser.set_defaults(func=cmd_status)
