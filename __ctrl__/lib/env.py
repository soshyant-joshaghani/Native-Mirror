"""`__ctrl__/.env`: the handful of settings that must not be committed.

`static/app.json` is the app, and it is tracked — it describes what gets built. Signing
passwords are not that: they live here, in a file git never sees, beside an `.env.example`
that lists every key with a comment. The process environment wins over the file, so a
machine that keeps its secrets elsewhere (or CI) can pass them in without writing one.

Blank counts as not set, so a key can sit in `.env` unfilled as documentation.

A mirror kept inside a product, as `<product>/mirror/`, also takes the product's colours from
the product's own `__ctrl__/.env`; signing settings are never read from there.
"""

from __future__ import annotations

import os
from pathlib import Path

from lib.paths import CTRL, ROOT

ENV_FILE = CTRL / ".env"
EXAMPLE_FILE = CTRL / ".env.example"
PRODUCT_ENV_FILE = ROOT.parent / "__ctrl__" / ".env"


def read_env_file(path: Path = ENV_FILE) -> dict[str, str]:
    """An env file as a dict. Missing file, blank lines and comments are all simply nothing."""
    out: dict[str, str] = {}
    if not path.is_file():
        return out
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, raw = line.partition("=")
        key = key.strip().removeprefix("export ").strip()
        out[key] = raw.strip().strip('"').strip("'")
    return out


def env_value(name: str) -> str | None:
    """One setting: the process environment first, then `.env`. Blank means not set."""
    value = os.environ.get(name)
    if not value:
        value = read_env_file().get(name)
    return value or None


def product_value(name: str) -> str | None:
    """One setting of the product this mirror sits in. Only for what describes the app, never for signing."""
    if ROOT.name != "mirror":
        return None
    return read_env_file(PRODUCT_ENV_FILE).get(name) or None


def env_flag(name: str) -> bool:
    return (env_value(name) or "").lower() in {"1", "true", "yes", "on"}


def configured() -> bool:
    return ENV_FILE.is_file()
