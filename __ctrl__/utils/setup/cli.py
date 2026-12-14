"""`setup`: configure this kit for one site, once.

A checkout of Native-Mirror mirrors one product. Setup writes
`__ctrl__/static/app.json`, derives every platform's icons from
`__ctrl__/static/icon.png`, and tells you what this machine can build. After it, `build`
and `dev` take no arguments but a platform.
"""

from __future__ import annotations

import argparse

from lib import icons
from lib.config import (
    App,
    app_configured,
    build_app,
    buildable_here,
    load_app_file,
    load_platforms,
    resolve_app,
    save_app_file,
    template,
)
from lib.paths import APP_FILE, ICON_FILE, STATIC, icons_dir
from lib.shell import CTRL_NAME, die, echo


def _write_icon_if_missing(force: bool) -> bool:
    """True when a placeholder was written, so setup can say to replace it."""
    if ICON_FILE.is_file() and not force:
        return False
    icons.write_default_icon(ICON_FILE)
    return True


def _summary(app: App) -> None:
    rows = [
        ("name", app.name),
        ("url", app.url),
        ("bundle id", app.bundle_id),
        ("version", f"{app.version} ({app.version_code})"),
        *((f"colours, {mode}", " ".join(app.colors[mode].values())) for mode in ("light", "dark")),
        ("scheme", f"{app.scheme}://"),
        ("deep links", ", ".join(app.deep_link_hosts) or "(none)"),
        ("stays in the app", ", ".join(app.internal_hosts)),
        ("push", "yes" if app.push else "no"),
    ]
    width = max(len(label) for label, _ in rows)
    for label, value in rows:
        echo(f"    {label:<{width}}  {value}")


def cmd_setup(args: argparse.Namespace) -> int:
    STATIC.mkdir(parents=True, exist_ok=True)
    configured = app_configured()

    # --- 1. app.json -------------------------------------------------------------------
    if args.url:
        if configured and not args.force:
            current = load_app_file().get("url")
            raise die(
                f"already set up for {current}.\n"
                f"       To change the URL:   {CTRL_NAME} app set url={args.url}\n"
                f"       To start over:       {CTRL_NAME} setup {args.url} --force"
            )
        data = template(args.url, name=args.name)
        save_app_file(data)
        echo(f"[setup] wrote {APP_FILE}")
    elif not configured:
        raise die(
            "nothing to set up yet: give the site this app should mirror.\n"
            f"       {CTRL_NAME} setup https://example.com\n"
            f"       {CTRL_NAME} setup https://example.com --name \"Example\""
        )
    else:
        # Re-running setup on a configured kit: re-validate and regenerate, change nothing.
        data = load_app_file()
        if args.name:
            data["name"] = args.name
            save_app_file(data)
        echo(f"[setup] using {APP_FILE}")

    # --- 2. icon ------------------------------------------------------------------------
    placeholder = _write_icon_if_missing(args.reset_icon)
    if placeholder:
        echo(f"[setup] wrote a placeholder {ICON_FILE.name} — replace it with your own")

    # --- 3. validate --------------------------------------------------------------------
    app = build_app(load_app_file())
    echo("")
    _summary(app)
    echo("")

    # --- 4. icons for every platform ----------------------------------------------------
    echo(f"[setup] icons from {ICON_FILE.name}:")
    for platform in load_platforms():
        icons.ensure(
            platform["id"],
            app.icon,
            background=app.icon_background,
            app_id=app.id,
            force=True,
            quiet=False,
        )
    echo("")

    # --- 5. what this machine can do ----------------------------------------------------
    here = [item for item in load_platforms() if buildable_here(item)]
    elsewhere = [item for item in load_platforms() if not buildable_here(item)]
    echo("[setup] on this machine you can build:")
    for item in here:
        note = "" if item["status"] == "ready" else f"   ({item['status']})"
        echo(f"    {item['id']:<8} {item['label']}{note}")
    if elsewhere:
        echo(f"    not here: {', '.join(item['id'] for item in elsewhere)}")
    echo("")

    echo("  next:")
    if placeholder:
        echo(f"    1. replace {ICON_FILE} with your 1024x1024 icon, then run setup again")
    echo(f"    {CTRL_NAME} doctor                 what each platform still needs")
    echo(f"    {CTRL_NAME} dev windows            build and run it here")
    echo(f"    {CTRL_NAME} build android          an APK in dist/{app.id}/android")
    echo(f"    {CTRL_NAME} app set key=value      change anything in app.json")
    echo("")
    return 0


def cmd_status(_: argparse.Namespace) -> int:
    """Whether this kit is configured, in one glance."""
    if not app_configured():
        echo("")
        echo(f"  not set up. Run:  {CTRL_NAME} setup https://example.com")
        echo("")
        return 0
    app = resolve_app()
    echo("")
    _summary(app)
    echo("")
    stale = [
        item["id"]
        for item in load_platforms()
        if icons.is_stale(app.icon, icons_dir(item["id"]))
    ]
    if stale:
        echo(f"  icons out of date for: {', '.join(stale)}   ({CTRL_NAME} setup)")
        echo("")
    return 0


def build_setup_subparser(sub: argparse._SubParsersAction) -> None:
    parser = sub.add_parser(
        "setup",
        help="configure this kit for one site, and generate its icons",
        description=(
            "Writes __ctrl__/static/app.json and derives every platform's icons from "
            "__ctrl__/static/icon.png. Run it once per product; run it again after "
            "replacing the icon."
        ),
        epilog=(
            f"  {CTRL_NAME} setup https://example.com\n"
            f"  {CTRL_NAME} setup https://example.com --name \"Example\"\n"
            f"  {CTRL_NAME} setup                      re-validate and regenerate icons\n"
            f"  {CTRL_NAME} setup <url> --force        start over with a different site\n"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("url", nargs="?", help="the site to mirror, e.g. https://example.com")
    parser.add_argument("--name", help="display name (default: taken from the host)")
    parser.add_argument(
        "--force", action="store_true", help="overwrite an app.json that is already set up"
    )
    parser.add_argument(
        "--reset-icon",
        action="store_true",
        help="rewrite static/icon.png as the placeholder",
    )
    parser.set_defaults(func=cmd_setup)

    entry = sub.add_parser("status", help="what this kit is configured to build")
    entry.set_defaults(func=cmd_status)
