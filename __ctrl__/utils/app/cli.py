"""`app`: read and change __ctrl__/static/app.json.

The file is meant to be edited by hand — it is short, ordered and fully written out.
These commands exist so a change can be scripted, and so a typo is caught before a build
rather than inside a compiler.
"""

from __future__ import annotations

import argparse

from lib.config import (
    KNOWN_FIELDS,
    LIST_FIELDS,
    build_app,
    coerce,
    load_app_file,
    resolve_app,
    save_app_file,
)
from lib.paths import APP_FILE, ICON_FILE
from lib.shell import CTRL_NAME, die, echo


def cmd_show(_: argparse.Namespace) -> int:
    app = resolve_app()
    rows = [
        ("id", app.id),
        ("name", app.name),
        ("url", app.url),
        ("bundle_id", app.bundle_id),
        ("version", f"{app.version} ({app.version_code})"),
        ("icon", str(ICON_FILE)),
        ("theme / background", f"{app.theme_color} / {app.background_color}"),
        ("user agent suffix", app.user_agent_suffix or "(unchanged)"),
        ("scheme", f"{app.scheme}://"),
        ("deep link hosts", ", ".join(app.deep_link_hosts) or "(none)"),
        ("stays in the app", ", ".join(app.internal_hosts)),
        ("always external", ", ".join(app.external_hosts) or "(none)"),
        ("push", "yes" if app.push else "no"),
        ("orientation", app.orientation),
        ("fullscreen / zoom", f"{app.fullscreen} / {app.zoom}"),
        ("context menu / devtools", f"{app.context_menu} / {app.devtools}"),
        (
            "window",
            (
                f"{app.window['width']}x{app.window['height']} "
                f"min {app.window['min_width']}x{app.window['min_height']} "
                f"remember={app.window.get('remember', True)}"
            ),
        ),
    ]
    width = max(len(label) for label, _ in rows)
    echo("")
    for label, value in rows:
        echo(f"  {label:<{width}}  {value}")
    echo("")
    echo(f"  {APP_FILE}")
    echo("")
    return 0


def cmd_set(args: argparse.Namespace) -> int:
    data = load_app_file()
    changed: list[str] = []

    for item in args.assignments:
        key, sep, value = item.partition("=")
        if not sep:
            raise die(f"expected KEY=VALUE, got {item!r}")
        key = key.strip().replace("-", "_")
        if key not in KNOWN_FIELDS:
            close = ", ".join(sorted(k for k in KNOWN_FIELDS if k.startswith(key[:3])))
            raise die(
                f"unknown field {key!r}."
                + (f" Did you mean: {close}?" if close else "")
                + "\n       See __docs__/app.md for every field."
            )
        if key == "window":
            raise die(
                "window is an object; edit it in app.json directly, e.g.\n"
                '         "window": { "width": 1280, "height": 860, "remember": true }'
            )
        data[key] = coerce(key, value.strip())
        changed.append(key)

    # Reject the whole edit if the result would not build.
    build_app(data)
    save_app_file(data)

    for key in changed:
        shown = data[key]
        if key in LIST_FIELDS:
            shown = ", ".join(shown) or "(none)"
        echo(f"{key} = {shown}")
    echo(f"  written to {APP_FILE}")
    return 0


def cmd_path(_: argparse.Namespace) -> int:
    echo(str(APP_FILE))
    return 0


def build_app_subparser(sub: argparse._SubParsersAction) -> None:
    parser = sub.add_parser(
        "app",
        help="show or change the configured app",
        description="Reads and edits __ctrl__/static/app.json.",
        epilog=(
            f"  {CTRL_NAME} app\n"
            f"  {CTRL_NAME} app set url=https://staging.example.com\n"
            f"  {CTRL_NAME} app set name=\"Example\" version=0.2.0 version_code=2\n"
            f"  {CTRL_NAME} app set allow_hosts=pay.example.net,id.example.net\n"
            f"  {CTRL_NAME} app set push=true devtools=false\n"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    inner = parser.add_subparsers(dest="app_command")

    entry = inner.add_parser("show", help="every resolved field, defaults filled in")
    entry.set_defaults(func=cmd_show)

    entry = inner.add_parser("set", help="change one or more fields")
    entry.add_argument(
        "assignments",
        nargs="+",
        metavar="KEY=VALUE",
        help="e.g. url=https://example.com, push=true, allow_hosts=a.com,b.com",
    )
    entry.set_defaults(func=cmd_set)

    entry = inner.add_parser("path", help="print the path of app.json")
    entry.set_defaults(func=cmd_path)

    parser.set_defaults(func=cmd_show)
