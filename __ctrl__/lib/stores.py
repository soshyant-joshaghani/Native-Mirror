"""What each store takes from a mirror (static/stores.json).

A store entry says which platforms and formats the store takes, and may change the build for that store:

    "official-ir": {
      "label": "herogram.ir",
      "platforms": { "android": { "format": "apk", "key": "sideload" } },
      "app": { "url": "https://herogram.ir", "deep_link_hosts": ["herogram.ir"] },
      "extensions": true
    }

`app` holds app.json fields for this store's builds, merged over app.json one field at a time (a field given here
replaces the whole field). `extensions` compiles the copy's extensions/ in; without it a build has none.
"""

from __future__ import annotations

import json

from lib.paths import STATIC
from lib.shell import die

STORES_FILE = STATIC / "stores.json"
# Other spellings people type.
ALIASES = {"bazaar": "caffebazaar", "play": "google-play", "microsoft": "microsoft-store", "apple": "apple-store"}
ENTRY_KEYS = {"_comment", "label", "platforms", "app", "extensions"}
PLATFORM_KEYS = {"format", "key"}


def _check(store_id: str, entry: object) -> dict:
    where = f"stores.json `{store_id}`"
    if not isinstance(entry, dict):
        raise die(f"{where} should be an object")
    unknown = set(entry) - ENTRY_KEYS
    if unknown:
        raise die(f"{where}: unknown field(s) {', '.join(sorted(unknown))}. Known: {', '.join(sorted(ENTRY_KEYS))}")
    platforms = entry.get("platforms")
    if not isinstance(platforms, dict) or not platforms:
        raise die(f"{where}: `platforms` names at least one platform and its format")
    for name, spec in platforms.items():
        if not isinstance(spec, dict) or "format" not in spec or set(spec) - PLATFORM_KEYS:
            raise die(f"{where}: platforms.{name} holds `format` and, for android, `key`")
    if "app" in entry and not isinstance(entry["app"], dict):
        raise die(f"{where}: `app` is an object of app.json fields")
    if "extensions" in entry and not isinstance(entry["extensions"], bool):
        raise die(f"{where}: `extensions` is true or false")
    return entry


def load_stores() -> dict[str, dict]:
    try:
        stores = json.loads(STORES_FILE.read_text(encoding="utf-8"))["stores"]
    except (OSError, ValueError, KeyError) as err:
        raise die(f"cannot read {STORES_FILE}: {err}")
    return {store_id: _check(store_id, entry) for store_id, entry in stores.items()}


def store_ids() -> list[str]:
    return list(load_stores())


def get_store(name: str) -> tuple[str, dict]:
    """(id, entry) for a store's name or alias."""
    stores = load_stores()
    key = name.strip().lower()
    key = ALIASES.get(key, key)
    if key not in stores:
        raise die(f"unknown store {name!r}. Stores: {', '.join(stores)}")
    return key, stores[key]
