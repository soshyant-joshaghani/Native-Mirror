"""`clean`: remove build output. Sources, app.json and icon.png are never touched."""

from __future__ import annotations

import argparse
import shutil

from lib.config import app_configured, get_platform, load_platforms, resolve_app
from lib.kit import BACKUP_DIR
from lib.paths import CACHE, DIST, STATIC_ICONS, generated_dir
from lib.shell import echo


def _remove(folder, label: str) -> int:
    if not folder.exists():
        return 0
    shutil.rmtree(folder, ignore_errors=True)
    echo(f"removed {label}")
    return 1


def cmd_clean(args: argparse.Namespace) -> int:
    one = args.platform and args.platform != "all"
    platforms = [get_platform(args.platform)] if one else load_platforms()
    removed = 0

    for platform in platforms:
        removed += _remove(generated_dir(platform["dir"]), str(generated_dir(platform["dir"])))

    if args.dist:
        if app_configured():
            app_id = resolve_app().id
            for platform in platforms:
                removed += _remove(DIST / app_id / platform["id"], f"{DIST / app_id / platform['id']}")
            # Leave dist/<app> behind only if something else is still in it.
            if (DIST / app_id).is_dir() and not any((DIST / app_id).iterdir()):
                (DIST / app_id).rmdir()
        else:
            removed += _remove(DIST, str(DIST))

    if args.icons:
        removed += _remove(STATIC_ICONS, f"{STATIC_ICONS}  (setup regenerates them)")

    if args.cache:
        removed += _remove(CACHE, f"{CACHE}  (the WebView2 SDK will be fetched again)")

    if args.backups:
        sets = len([item for item in BACKUP_DIR.iterdir()]) if BACKUP_DIR.is_dir() else 0
        removed += _remove(BACKUP_DIR, f"{BACKUP_DIR}  ({sets} set(s) kept by update)")
    elif BACKUP_DIR.is_dir():
        # They are the safety net for `update --force`, so never swept without asking.
        sets = len([item for item in BACKUP_DIR.iterdir()])
        echo(f"note: {sets} update backup set(s) in {BACKUP_DIR} — remove with --backups")

    if not removed:
        echo("nothing to remove")
    return 0


def build_clean_subparser(sub: argparse._SubParsersAction) -> None:
    parser = sub.add_parser(
        "clean",
        help="remove .generated/, and with --dist the built artifacts",
        description="Removes build output only.",
    )
    parser.add_argument("platform", nargs="?", help="one platform, or all (the default)")
    parser.add_argument("--dist", action="store_true", help="also remove this app's artifacts")
    parser.add_argument("--icons", action="store_true", help="also remove the generated icons")
    parser.add_argument("--cache", action="store_true", help="also remove the downloaded SDKs")
    parser.add_argument(
        "--backups",
        action="store_true",
        help="also remove __ctrl__/.update-backup (copies update kept of replaced files)",
    )
    parser.set_defaults(func=cmd_clean)
