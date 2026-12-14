"""`icons`: derive every platform's icons from __ctrl__/static/icon.png.

`setup` does this, and a build does it for its own platform if the files are missing or
older than the source. This command is for looking at the results, or for regenerating
after replacing the PNG without re-running setup.
"""

from __future__ import annotations

import argparse

from lib import icons
from lib.config import get_platform, load_platforms, resolve_app
from lib.paths import ICON_FILE, STATIC_ICONS, icons_dir
from lib.shell import CTRL_NAME, echo


def cmd_build(args: argparse.Namespace) -> int:
    app = resolve_app()
    wanted = (
        [get_platform(args.platform)["id"]] if args.platform else [p["id"] for p in load_platforms()]
    )
    echo(f"source: {ICON_FILE}")
    for platform_id in wanted:
        icons.ensure(
            platform_id,
            app.icon,
            background=app.icon_background,
            app_id=app.id,
            force=args.force,
            quiet=False,
        )
    return 0


def cmd_list(_: argparse.Namespace) -> int:
    app = resolve_app()
    echo("")
    echo(f"  source: {ICON_FILE}")
    echo("")
    for platform in load_platforms():
        folder = icons_dir(platform["id"])
        files = sorted(item for item in folder.rglob("*") if item.is_file()) if folder.is_dir() else []
        state = "stale" if icons.is_stale(app.icon, folder) else "ok"
        echo(f"  {platform['id']:<8} {state:<6} {len(files):>3} files  {folder}")
    echo("")
    echo(f"  regenerate:  {CTRL_NAME} setup      (or icons build --force)")
    echo("")
    return 0


def cmd_reset(args: argparse.Namespace) -> int:
    """Write the placeholder icon, for a kit that has not been given a real one yet."""
    if ICON_FILE.is_file() and not args.force:
        echo(f"{ICON_FILE} already exists. Pass --force to replace it with the placeholder.")
        return 0
    icons.write_default_icon(ICON_FILE)
    echo(f"wrote {ICON_FILE}")
    echo(f"  now run:  {CTRL_NAME} setup")
    return 0


def build_icons_subparser(sub: argparse._SubParsersAction) -> None:
    parser = sub.add_parser(
        "icons",
        help="generate the per-platform icons from static/icon.png",
        description=(
            f"One 1024x1024 PNG at {ICON_FILE.name} becomes every platform's format, "
            f"under {STATIC_ICONS.name}/."
        ),
    )
    inner = parser.add_subparsers(dest="icons_command")

    entry = inner.add_parser("build", help="generate icons (only what is out of date)")
    entry.add_argument("--platform", help="just one platform")
    entry.add_argument("--force", action="store_true", help="regenerate even if up to date")
    entry.set_defaults(func=cmd_build)

    entry = inner.add_parser("list", help="what has been generated, and whether it is current")
    entry.set_defaults(func=cmd_list)

    entry = inner.add_parser("reset", help="write the placeholder static/icon.png")
    entry.add_argument("--force", action="store_true", help="replace an existing icon.png")
    entry.set_defaults(func=cmd_reset)

    parser.set_defaults(func=cmd_list)
