"""Pulling this kit's own source from upstream, without touching what you configured.

A mirror is a copy of Native-Mirror with two files of its own: `static/app.json` and
`static/icon.png`. `update` replaces the kit around them from
https://github.com/soshyant-joshaghani/Native-Mirror and leaves those alone.

No git required: GitHub serves any ref as a tarball, which is all this needs. The kit
already fetches the WebView2 SDK the same way.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import tarfile
import tempfile
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, UTC
from pathlib import Path

from lib.paths import ROOT
from lib.shell import die, echo

# This kit's version: a copy reports it in the channel's `hello`, and kit.lock.json records the commit beside it.
KIT_VERSION = "1.4.0"

REPO = "soshyant-joshaghani/Native-Mirror"
DEFAULT_REF = "master"
LOCK_FILE = ROOT / "kit.lock.json"
BACKUP_DIR = ROOT / "__ctrl__" / ".update-backup"

# Yours, never written and never deleted by an update. Anchored paths, not bare names:
# `build` as a name would also match __ctrl__/utils/build, the CLI's own source.
KEEP_PATHS = (
    "kit.lock.json",
    ".git",
    "__ctrl__/static/app.json",
    "__ctrl__/static/icon.png",
    "__ctrl__/static/icons",
    # The fingerprints of this mirror's own signing keys, and the passwords that open
    # them: per copy, and one of the two is a secret.
    "__ctrl__/static/signers.json",
    # Which stores this copy builds for, and how each store's build differs (its own `app` fields, extensions).
    # The kit's file is the starting point; from there it is the copy's.
    "__ctrl__/static/stores.json",
    # The copy's own native code (the installer kit, say). Never read, written or deleted by an update.
    "extensions",
    "__ctrl__/.env",
    "__ctrl__/.venv",
    "__ctrl__/.cache",
    "__ctrl__/.run",
    "__ctrl__/.update-backup",
    "dist",
    # Keystores and certificates live here. The kit ships a README and a .gitignore for
    # it, but nothing is worth the risk of touching this folder.
    "safe",
    "android/.gradle",
    "android/build",
    "android/app/build",
    "android/local.properties",
    "android/app/google-services.json",
    "ios/profiles",
)
KEEP_NAMES = (".generated", "__pycache__", ".ruff_cache", ".DS_Store")


def is_yours(relative: str) -> bool:
    """True for a path an update must not write to or delete."""
    parts = relative.split("/")
    if any(part in KEEP_NAMES for part in parts):
        return True
    return any(relative == keep or relative.startswith(keep + "/") for keep in KEEP_PATHS)


def digest(path: Path) -> str:
    """sha256 of a file, with line endings normalised for text.

    A Windows checkout holds CRLF while the repository - and so the tarball GitHub
    serves - holds LF. Hashing the raw bytes would report every text file in the kit as
    locally modified on every update.
    """
    data = path.read_bytes()
    if b"\x00" not in data[:8192]:
        data = data.replace(b"\r\n", b"\n")
    return hashlib.sha256(data).hexdigest()


def scan(root: Path) -> dict[str, str]:
    """{relative path: sha256} for every file an update is allowed to manage."""
    out: dict[str, str] = {}
    for item in root.rglob("*"):
        if not item.is_file():
            continue
        relative = item.relative_to(root).as_posix()
        if is_yours(relative):
            continue
        out[relative] = digest(item)
    return out


# --- fetching ----------------------------------------------------------------------------------


def _request(url: str, *, timeout: float = 30.0):
    # A generic client name: GitHub wants a User-Agent, and it is no place for yours.
    return urllib.request.Request(url, headers={"User-Agent": "native-mirror-ctrl"})


def resolve_ref(ref: str) -> dict:
    """Ask GitHub what commit a branch or tag points at. Best effort: the tarball works
    without this, the lock file is just less informative."""
    url = f"https://api.github.com/repos/{REPO}/commits/{ref}"
    try:
        with urllib.request.urlopen(_request(url), timeout=20) as response:
            data = json.loads(response.read().decode("utf-8"))
        return {
            "sha": data.get("sha", ""),
            "date": (data.get("commit", {}).get("committer", {}) or {}).get("date", ""),
            "message": (data.get("commit", {}) or {}).get("message", "").splitlines()[:1],
        }
    except (urllib.error.URLError, OSError, ValueError, KeyError, IndexError):
        return {"sha": "", "date": "", "message": []}


def download(ref: str, into: Path) -> Path:
    """Unpack the upstream tree into `into`, and return the directory holding its root."""
    url = f"https://codeload.github.com/{REPO}/tar.gz/refs/heads/{ref}"
    archive = into / "kit.tar.gz"
    try:
        with urllib.request.urlopen(_request(url), timeout=120) as response, archive.open("wb") as out:
            shutil.copyfileobj(response, out)
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            # Not a branch; try it as a tag.
            url = f"https://codeload.github.com/{REPO}/tar.gz/refs/tags/{ref}"
            try:
                with urllib.request.urlopen(_request(url), timeout=120) as response, archive.open("wb") as out:
                    shutil.copyfileobj(response, out)
            except (urllib.error.URLError, OSError) as inner:
                raise die(f"no branch or tag {ref!r} in {REPO} ({inner})") from None
        else:
            raise die(f"could not download {url}: {exc}") from None
    except (urllib.error.URLError, OSError) as exc:
        raise die(
            f"could not reach GitHub ({exc}).\n"
            f"       The kit lives at https://github.com/{REPO}"
        ) from None

    unpacked = into / "unpacked"
    unpacked.mkdir()
    with tarfile.open(archive) as bundle:
        # filter="data" refuses absolute paths, parent traversal, links and devices.
        bundle.extractall(unpacked, filter="data")

    roots = [item for item in unpacked.iterdir() if item.is_dir()]
    if len(roots) != 1:
        raise die(f"unexpected archive layout: {len(roots)} top-level directories")
    return roots[0]


# --- planning ----------------------------------------------------------------------------------


@dataclass
class Plan:
    added: list[str] = field(default_factory=list)
    updated: list[str] = field(default_factory=list)
    unchanged: list[str] = field(default_factory=list)
    # Kit files this checkout changed since the last update: overwriting them loses work.
    edited: list[str] = field(default_factory=list)
    # Files a previous update installed that upstream has since dropped.
    removed: list[str] = field(default_factory=list)

    @property
    def touches_anything(self) -> bool:
        return bool(self.added or self.updated or self.removed)


def load_lock() -> dict:
    if not LOCK_FILE.is_file():
        return {}
    try:
        return json.loads(LOCK_FILE.read_text(encoding="utf-8"))
    except ValueError:
        return {}


def make_plan(upstream_root: Path, lock: dict) -> Plan:
    local = scan(ROOT)
    remote = scan(upstream_root)
    installed: dict[str, str] = lock.get("files", {})
    plan = Plan()

    for relative, remote_hash in sorted(remote.items()):
        local_hash = local.get(relative)
        if local_hash is None:
            plan.added.append(relative)
        elif local_hash == remote_hash:
            plan.unchanged.append(relative)
        elif installed.get(relative) not in (None, local_hash):
            # It differs from upstream *and* from what the last update put there.
            plan.edited.append(relative)
        else:
            plan.updated.append(relative)

    # Only ever remove something a previous update installed; never a stray local file.
    for relative in sorted(installed):
        if relative not in remote and relative in local:
            plan.removed.append(relative)

    return plan


def apply_plan(upstream_root: Path, plan: Plan, *, force: bool) -> Path | None:
    """Write the update. Returns the backup directory, when one was needed."""
    backup: Path | None = None
    stamp = datetime.now(UTC).strftime("%Y%m%d_%H%M%S")

    def keep_a_copy(relative: str) -> None:
        nonlocal backup
        if backup is None:
            backup = BACKUP_DIR / stamp
        target = backup / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / relative, target)

    for relative in plan.updated + (plan.edited if force else []):
        if (ROOT / relative).is_file():
            keep_a_copy(relative)
        target = ROOT / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(upstream_root / relative, target)

    for relative in plan.added:
        target = ROOT / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(upstream_root / relative, target)

    for relative in plan.removed:
        keep_a_copy(relative)
        (ROOT / relative).unlink(missing_ok=True)

    # Leave no empty directories behind.
    for relative in plan.removed:
        parent = (ROOT / relative).parent
        while parent != ROOT and parent.is_dir() and not any(parent.iterdir()):
            parent.rmdir()
            parent = parent.parent

    return backup


def write_lock(ref: str, meta: dict, upstream_root: Path) -> None:
    """Record what was installed, so the next update can tell your edits from upstream's."""
    payload = {
        "_comment": (
            "Written by `native-mirror-ctrl update`. It records which upstream version "
            "this mirror holds, and the hash of every file that update installed — which "
            "is how the next update can tell a local edit from an upstream change. "
            "Commit it. static/app.json and static/icon.png are yours and are not listed."
        ),
        "repo": f"https://github.com/{REPO}",
        "ref": ref,
        "commit": meta.get("sha", ""),
        "committed": meta.get("date", ""),
        "updated": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "files": scan(upstream_root),
    }
    LOCK_FILE.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def describe_lock(lock: dict) -> str:
    if not lock:
        return "never updated from upstream"
    commit = (lock.get("commit") or "")[:7] or "?"
    return f"{lock.get('ref', '?')} @ {commit}, pulled {lock.get('updated', '?')}"


def temporary() -> tempfile.TemporaryDirectory:
    return tempfile.TemporaryDirectory(prefix="native-mirror-update-")


def report(plan: Plan, *, limit: int = 12) -> None:
    def show(label: str, items: list[str]) -> None:
        if not items:
            return
        echo(f"  {label} ({len(items)})")
        for relative in items[:limit]:
            echo(f"    {relative}")
        if len(items) > limit:
            echo(f"    … and {len(items) - limit} more")

    show("new", plan.added)
    show("updated", plan.updated)
    show("removed upstream", plan.removed)
    show("CHANGED HERE — would be overwritten", plan.edited)
    if not plan.touches_anything and not plan.edited:
        echo("  already up to date")
