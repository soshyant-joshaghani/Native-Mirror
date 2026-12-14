"""What each store takes from a mirror (static/stores.json)."""

from __future__ import annotations

import json

from lib.paths import STATIC
from lib.shell import die

STORES_FILE = STATIC / "stores.json"
# Other spellings people type.
ALIASES = {"bazaar": "caffebazaar", "play": "google-play", "microsoft": "microsoft-store", "apple": "apple-store"}


def load_stores() -> dict[str, dict]:
    try:
        return json.loads(STORES_FILE.read_text(encoding="utf-8"))["stores"]
    except (OSError, ValueError, KeyError) as err:
        raise die(f"cannot read {STORES_FILE}: {err}")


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
