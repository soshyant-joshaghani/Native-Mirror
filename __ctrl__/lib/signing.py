"""Android signing: one keystore per mirror, kept in `safe/`, only the fingerprint committed.

A release APK or AAB has to be signed by a key that never changes. Android identifies an
installed app by its certificate, so the day that key is lost is the day every user has to
uninstall and reinstall. The key is therefore made once, by a person, on a machine they
trust:

    native-mirror-ctrl keys init

That writes `safe/<app>-sideload.jks` (git never sees `safe/`) and records the
certificate's SHA-256 in `__ctrl__/static/signers.json`, which **is** committed. A
fingerprint is public — every signed APK carries it — and having it in the repo is how a
later build can tell the right key from a wrong one, or from the debug key.

Passwords come from `__ctrl__/.env` (`KEYSTORE_PASSWORD_SIDELOAD`, see `.env.example`), or
are typed into keytool's own prompt. They never go on a command line, where any process
list on the machine would show them: keytool is answered down a pipe, and Gradle reads the
password from `.generated/signing.properties`, which the build deletes the moment it ends.

Two keys are known, because Android needs two:

| key | signs | verified by |
|-----|-------|-------------|
| `sideload` | the APK you hand out yourself, Myket, Bazaar | the device, forever |
| `play` | the AAB uploaded to Google Play | Play, which re-signs with its own key |
"""

from __future__ import annotations

import getpass
import hashlib
import json
import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from lib.env import ENV_FILE, EXAMPLE_FILE, env_value
from lib.paths import ROOT, SAFE, STATIC
from lib.shell import CTRL_NAME, capture, die, echo, warn
from lib.toolchain import android_jdk, android_sdk, keytool_path

SIGNERS_FILE = STATIC / "signers.json"
KEY_IDS = ("sideload", "play")
DEBUG_KEYSTORE = Path.home() / ".android" / "debug.keystore"

SIGNERS_COMMENT = (
    "Public SHA-256 fingerprints of this mirror's own signing certificates. Written by "
    "`native-mirror-ctrl keys`. It is committed and holds no secret: a fingerprint is in "
    "every signed APK. The keystores themselves live in safe/, which git ignores."
)

BACKUP_NOTES = """\
Back this key up now. Android identifies an installed app by its certificate: losing this
keystore means nobody can ever update the app again - every user would have to uninstall.
  1. Copy the keystore to two offline, encrypted places, neither of them this machine.
  2. Put the password in the password manager, and name a second person who has it.
  3. Before the first public release, restore the copy elsewhere and sign with it once.
The file is in safe/, which git ignores. Never commit it, never put it in CI."""


# --- which key, which file -------------------------------------------------------------------


def _suffix(key_id: str) -> str:
    return key_id.upper().replace("-", "_")


def password_var(key_id: str) -> str:
    """`KEYSTORE_PASSWORD_SIDELOAD`, `KEYSTORE_PASSWORD_PLAY`."""
    return f"KEYSTORE_PASSWORD_{_suffix(key_id)}"


def key_password_var(key_id: str) -> str:
    """`KEY_PASSWORD_SIDELOAD` - only an old JKS whose key password differs needs it."""
    return f"KEY_PASSWORD_{_suffix(key_id)}"


def check_key_id(key_id: str) -> str:
    wanted = key_id.strip().lower()
    if wanted not in KEY_IDS:
        raise die(f"unknown key {key_id!r}. Known: {', '.join(KEY_IDS)}, or debug")
    return wanted


def default_key_id() -> str:
    """The key a release build reaches for when none was named. `SIGN_KEY` in .env."""
    return check_key_id(env_value("SIGN_KEY") or "sideload")


def keystore_path(app_id: str, key_id: str) -> Path:
    """`safe/<app>-<key>.jks`, unless .env points at a keystore kept somewhere else.

    That override is how several mirrors share one company-wide key: a relative path is
    read from the mirror's own root, so `../__ctrl__/safe/android/foxg-sideload.jks` means
    the project's ctrl folder beside it.
    """
    override = env_value(f"KEYSTORE_{_suffix(key_id)}")
    if override:
        path = Path(override).expanduser()
        return path if path.is_absolute() else (ROOT / path).resolve()
    return SAFE / f"{app_id}-{key_id}.jks"


def alias_for(app_id: str, key_id: str) -> str:
    """`KEY_ALIAS_<KEY>` when the keystore came from elsewhere, else `<app>-<key>`."""
    return env_value(f"KEY_ALIAS_{_suffix(key_id)}") or f"{app_id}-{key_id}"


def store_password(key_id: str) -> str | None:
    return env_value(password_var(key_id))


def key_password(key_id: str) -> str | None:
    return env_value(key_password_var(key_id)) or store_password(key_id)


# --- signers.json ----------------------------------------------------------------------------


def load_signers() -> dict:
    if not SIGNERS_FILE.is_file():
        return {"signers": {}}
    try:
        return json.loads(SIGNERS_FILE.read_text(encoding="utf-8"))
    except ValueError as exc:
        raise die(f"{SIGNERS_FILE} is not valid JSON: {exc}") from None


def recorded(key_id: str) -> dict:
    return load_signers().get("signers", {}).get(key_id, {})


def recorded_fingerprint(key_id: str) -> str | None:
    return recorded(key_id).get("sha256")


def record(key_id: str, fingerprint: str, keystore: Path, alias: str) -> None:
    doc = load_signers()
    doc["_comment"] = SIGNERS_COMMENT
    try:
        shown = keystore.relative_to(ROOT).as_posix()
    except ValueError:
        shown = keystore.name
    doc.setdefault("signers", {})[key_id] = {
        "sha256": fingerprint,
        "keystore": shown,
        "alias": alias,
        "recorded": date.today().isoformat(),
    }
    SIGNERS_FILE.parent.mkdir(parents=True, exist_ok=True)
    SIGNERS_FILE.write_text(
        json.dumps(doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )


def format_fingerprint(der: bytes) -> str:
    return _colons(hashlib.sha256(der).hexdigest().upper())


def _colons(digest: str) -> str:
    return ":".join(digest[index : index + 2] for index in range(0, len(digest), 2))


def same_fingerprint(left: str, right: str) -> bool:
    def bare(value: str) -> str:
        return "".join(ch for ch in value.upper() if ch in "0123456789ABCDEF")

    return bare(left) == bare(right)


# --- keytool ---------------------------------------------------------------------------------


def keytool() -> Path:
    found = keytool_path(android_jdk(android_sdk()))
    if found is None:
        raise die(
            "keytool not found. It comes with a JDK 17+:\n"
            "         winget install -e --id EclipseAdoptium.Temurin.17.JDK\n"
            f"       Then:  {CTRL_NAME} doctor android"
        )
    return found


def run_keytool(
    command: list[str], password: str | None, *, prompts: int, quiet: bool = False
) -> subprocess.CompletedProcess:
    """Run keytool, answering its password prompts over a pipe.

    keytool has no `-storepass:env` form - only `-storepass <arg>`, which would put the
    password in every process list on the machine. So it is typed into keytool's own
    prompts instead: by the person when there is no password to hand, and otherwise down
    stdin, which no other process can read. `prompts` is how many times keytool asks
    (twice when it is making a keystore, since it asks again to confirm).
    """
    if not password:
        # No password known: keytool talks to the real console and asks for it there.
        return subprocess.run(command, check=False)
    answers = (password + "\n") * max(prompts, 1)
    return subprocess.run(
        command,
        input=answers,
        text=True,
        check=False,
        capture_output=quiet,
    )


def certificate_fingerprint(keystore: Path, alias: str, password: str | None) -> str | None:
    """The SHA-256 of one keystore entry's certificate, or None when it cannot be read."""
    if not keystore.is_file():
        return None
    tool = keytool_path(android_jdk(android_sdk()))
    if tool is None:
        return None
    with tempfile.TemporaryDirectory() as tmp:
        cert = Path(tmp) / "cert.cer"
        done = run_keytool(
            [
                str(tool), "-exportcert",
                "-keystore", str(keystore),
                "-alias", alias,
                "-file", str(cert),
            ],
            password,
            prompts=1,
            quiet=True,
        )
        if done.returncode != 0 or not cert.is_file():
            return None
        return format_fingerprint(cert.read_bytes())


def debug_fingerprint() -> str | None:
    return certificate_fingerprint(DEBUG_KEYSTORE, "androiddebugkey", "android")


# --- the certificate's name ------------------------------------------------------------------

CERT_FIELDS = (
    ("CN", "Your name or the company (CN), e.g. FoxG"),
    ("O", "Organisation (O)"),
    ("OU", "Unit (OU), optional"),
    ("L", "City (L), e.g. Tehran"),
    ("ST", "State or province (ST), optional"),
    ("C", "Two-letter country code (C), e.g. IR"),
)


def cert_var(field: str) -> str:
    """`KEY_CERT_CN`, `KEY_CERT_O`, `KEY_CERT_C`, ... - see `.env.example`."""
    return f"KEY_CERT_{field}"


def valid_country(code: str) -> bool:
    """A certificate's country is the ISO code (IR, DE, US), never a dialling code."""
    return len(code) == 2 and code.isascii() and code.isalpha()


def _rdn(value: str) -> str:
    """Escape one field of a certificate name (RFC 4514), so a comma cannot split it."""
    special = ',+"\\<>;='
    out = "".join("\\" + ch if ch in special else ch for ch in value.strip())
    return "\\" + out if out.startswith("#") else out


def certificate_name() -> str:
    """The name inside the certificate: `KEY_CERT_*` where set, asked here otherwise.

    It is permanent and public - it is in every APK this key ever signs - so the country is
    checked here rather than taken as typed, because keytool accepts anything at all.
    """
    echo("The name written into the certificate. It is permanent and public:")
    echo("anyone can read it out of an APK.")
    values: dict[str, str] = {}
    for field, label in CERT_FIELDS:
        preset = env_value(cert_var(field))
        if preset is not None:
            values[field] = preset.strip()
            echo(f"  {field} = {values[field]}   (from {cert_var(field)} in .env)")
            if field == "C" and not valid_country(values[field]):
                raise die(
                    f"{cert_var('C')} must be a two-letter country code such as IR, "
                    f"not {values[field]!r}."
                )
            continue
        if not sys.stdin.isatty():
            raise die(
                f"{cert_var(field)} is not set and there is nobody to ask.\n"
                f"       Fill the KEY_CERT_* keys in {ENV_FILE} "
                f"(see {EXAMPLE_FILE.name})."
            )
        if field == "C":
            while True:
                answer = input(f"  {label}: ").strip().upper()
                if valid_country(answer):
                    break
                echo("  Two letters, like IR, DE or US. +98 is a dialling code, not a country.")
            values[field] = answer
        else:
            values[field] = input(f"  {label}: ").strip()

    if not values.get("CN"):
        raise die("a certificate needs a name (CN).")
    order = (
        ("CN", values.get("CN", "")),
        ("OU", values.get("OU", "")),
        ("O", values.get("O", "")),
        ("L", values.get("L", "")),
        ("ST", values.get("ST", "")),
        ("C", values.get("C", "").upper()),
    )
    return ", ".join(f"{field}={_rdn(value)}" for field, value in order if value)


# --- making a key ----------------------------------------------------------------------------


def create_keystore(app_id: str, key_id: str) -> Path:
    """keytool -genkeypair into safe/. It refuses to overwrite: a key is made once."""
    keystore, alias = keystore_path(app_id, key_id), alias_for(app_id, key_id)
    if keystore.exists():
        raise die(f"{keystore} already exists; refusing to overwrite a signing key.")
    tool = keytool()
    keystore.parent.mkdir(parents=True, exist_ok=True)

    echo("")
    echo(f"  making the {key_id} key")
    echo(f"  {keystore}")
    echo(f"  alias {alias}")
    echo("")
    dname = certificate_name()
    echo("")
    echo(f"Certificate: {dname}")

    password = store_password(key_id)
    if password:
        echo(f"Using the password in {password_var(key_id)}.")
    else:
        echo("keytool asks for the password; type it yourself. Then put it in")
        echo(f"{ENV_FILE} as {password_var(key_id)}: a build cannot ask for it.")
    echo("")
    done = run_keytool(
        [
            str(tool), "-genkeypair", "-v",
            "-keystore", str(keystore),
            "-storetype", "PKCS12",
            "-alias", alias,
            "-keyalg", "RSA",
            "-keysize", "4096",
            "-validity", "10000",
            "-dname", dname,
        ],
        password,
        prompts=2,  # the new keystore's password, then the same again to confirm
    )
    if done.returncode != 0:
        keystore.unlink(missing_ok=True)
        raise die("keytool failed; no key was made.")
    return keystore


def record_existing(app_id: str, key_id: str) -> str:
    """Read a keystore that is already there, and write its fingerprint to signers.json."""
    keystore, alias = keystore_path(app_id, key_id), alias_for(app_id, key_id)
    if not keystore.is_file():
        raise die(f"no keystore at {keystore}")
    password = store_password(key_id)
    if not password and sys.stdin.isatty():
        password = getpass.getpass(f"Password for {keystore.name}: ") or None
    fingerprint = certificate_fingerprint(keystore, alias, password)
    if fingerprint is None:
        raise die(
            f"could not read {alias!r} out of {keystore}.\n"
            f"       Wrong password, or another alias - then set "
            f"KEY_ALIAS_{_suffix(key_id)} in .env.\n"
            f'       What is in there:  keytool -list -keystore "{keystore}"'
        )
    record(key_id, fingerprint, keystore, alias)
    return fingerprint


# --- what a build signs with -----------------------------------------------------------------


@dataclass
class Plan:
    """The key one build signs with, resolved before Gradle is called."""

    key_id: str | None  # None for the debug key
    keystore: Path
    alias: str
    store_password: str | None
    key_password: str | None
    label: str

    @property
    def is_debug(self) -> bool:
        return self.key_id is None

    def properties(self) -> dict[str, str]:
        """What goes into `.generated/signing.properties`, deleted after the build."""
        out = {"keystorePassword": self.store_password or ""}
        if self.key_password and self.key_password != self.store_password:
            out["keyPassword"] = self.key_password
        return out


def debug_plan() -> Plan:
    return Plan(
        key_id=None,
        keystore=DEBUG_KEYSTORE,
        alias="androiddebugkey",
        store_password="android",
        key_password="android",
        label="the DEBUG key",
    )


def _ask(question: str) -> bool:
    try:
        return input(f"{question} [Y/n] ").strip().lower() in ("", "y", "yes")
    except EOFError:
        return False


def _ask_password(key_id: str, keystore: Path) -> str | None:
    """Gradle cannot prompt, so a password that is not in .env is asked for here."""
    password = store_password(key_id)
    if password:
        return password
    if not sys.stdin.isatty():
        raise die(
            f"{password_var(key_id)} is not set, and a build cannot ask for a password.\n"
            f"       Put it in {ENV_FILE} (see {EXAMPLE_FILE.name}), or pass --keystore-pass."
        )
    return getpass.getpass(f"Password for {keystore.name}: ") or None


def _named_plan(app_id: str, key_id: str, *, create: bool) -> Plan:
    keystore, alias = keystore_path(app_id, key_id), alias_for(app_id, key_id)
    if not keystore.is_file():
        command = f"{CTRL_NAME} keys init --family {key_id}"
        if not create or not sys.stdin.isatty():
            raise die(
                f"no {key_id} signing key yet: {keystore} is missing.\n"
                f"       Make it on a machine you trust:  {command}"
            )
        echo(f"There is no {key_id} signing key yet ({keystore}).")
        echo("It is made once, here, and it can never be swapped: losing it means users")
        echo("can never update the app again.")
        if not _ask("Make it now?"):
            raise die(f"No key, nothing to sign with. Any time:  {command}")
        create_keystore(app_id, key_id)
        record_existing(app_id, key_id)
    password = _ask_password(key_id, keystore)
    return Plan(
        key_id=key_id,
        keystore=keystore,
        alias=alias,
        store_password=password,
        key_password=key_password(key_id) or password,
        label=f"the {key_id} key",
    )


def resolve(
    app_id: str,
    *,
    dev: bool,
    key: str | None = None,
    keystore: str | None = None,
    key_alias: str | None = None,
    keystore_pass: str | None = None,
) -> Plan:
    """Which key this build signs with.

    A debug build is the debug key, always. For a release: an explicit `--keystore` wins,
    then `--key <id>`, which offers to make that key when a person is here, then the
    default key if its keystore already exists - and failing all of that the debug key,
    which installs and runs but which no store accepts.
    """
    if dev:
        return debug_plan()

    if keystore:
        path = Path(keystore).expanduser()
        path = path if path.is_absolute() else (ROOT / path).resolve()
        if not path.is_file():
            raise die(f"keystore not found: {path}")
        if not key_alias:
            raise die("--keystore needs --key-alias")
        key_id = check_key_id(key) if key and key.lower() != "debug" else default_key_id()
        password = keystore_pass or _ask_password(key_id, path)
        return Plan(
            key_id=key_id,
            keystore=path,
            alias=key_alias,
            store_password=password,
            key_password=password,
            label=f"{path.name} ({key_alias})",
        )

    if key:
        if key.strip().lower() == "debug":
            return debug_plan()
        plan = _named_plan(app_id, check_key_id(key), create=True)
        if keystore_pass:
            plan.store_password = plan.key_password = keystore_pass
        return plan

    key_id = default_key_id()
    if keystore_path(app_id, key_id).is_file():
        return _named_plan(app_id, key_id, create=False)
    return debug_plan()


def check_against_record(plan: Plan, fingerprint: str | None) -> None:
    """Say so loudly when the key that just signed is not the one this mirror recorded."""
    if plan.is_debug or plan.key_id is None or not fingerprint:
        return
    known = recorded_fingerprint(plan.key_id)
    if known is None:
        record(plan.key_id, fingerprint, plan.keystore, plan.alias)
        echo(f"[android] recorded the {plan.key_id} fingerprint in {SIGNERS_FILE.name}")
    elif not same_fingerprint(known, fingerprint):
        warn(
            f"this build was signed by a different key than the recorded "
            f"{plan.key_id} one.\n"
            f"         recorded: {known}\n"
            f"         signed:   {fingerprint}\n"
            f"         An app installed from the recorded key will refuse this one."
        )


def apksigner_verify(apksigner: Path, artifact: Path, env: dict[str, str]) -> str | None:
    """`apksigner verify --print-certs`: the signer's SHA-256, "" when it does not verify."""
    out = capture(
        [
            str(apksigner), "verify", "--print-certs",
            "--min-sdk-version", "26",
            str(artifact),
        ],
        env=env,
    )
    if not out:
        return ""
    match = re.search(r"SHA-256 digest:\s*([0-9A-Fa-f]{64})", out)
    return _colons(match.group(1).upper()) if match else None
