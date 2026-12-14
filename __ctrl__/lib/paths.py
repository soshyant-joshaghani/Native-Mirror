"""Where everything lives. One place, so no module guesses a relative path."""

from __future__ import annotations

from pathlib import Path

CTRL = Path(__file__).resolve().parents[1]
ROOT = CTRL.parent

# The two files you edit, and the one you replace. static/.gitignore keeps exactly these
# three and drops everything else, so the icons generated beside them stay out of git.
STATIC = CTRL / "static"
APP_FILE = STATIC / "app.json"
ICON_FILE = STATIC / "icon.png"
STATIC_ICONS = STATIC / "icons"

PLATFORMS_FILE = CTRL / "platforms.json"
CACHE = CTRL / ".cache"
DIST = ROOT / "dist"
SAFE = ROOT / "safe"


def client_dir(platform_dir: str) -> Path:
    return ROOT / platform_dir


def generated_dir(platform_dir: str) -> Path:
    """Rendered config and other build artifacts for one client. Git-ignored, safe to wipe."""
    return ROOT / platform_dir / ".generated"


def icons_dir(platform_id: str) -> Path:
    """Where `setup` puts the icons it derives from static/icon.png, per platform."""
    return STATIC_ICONS / platform_id


def dist_dir(app_id: str, platform_id: str, store: str = "") -> Path:
    """dist/<app>/<platform>, or dist/<app>/<store>/<platform> for a `publish`."""
    base = DIST / app_id / store if store else DIST / app_id
    return base / platform_id
