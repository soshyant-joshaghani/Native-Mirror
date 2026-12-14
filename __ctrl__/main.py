#!/usr/bin/env python3
"""native-mirror control — build and run a website as a native app, per platform.

Run from this folder:  native-mirror-ctrl.bat <command>
With no command it drops into a prompt.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

# The Windows console defaults to a legacy code page, which turns every dash and arrow in
# this tool's output into a question mark — and mangles a non-ASCII app name outright.
for stream in (sys.stdout, sys.stderr):
    try:
        stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    except (AttributeError, ValueError, OSError):
        pass

from lib.shell import CTRL_NAME, echo
from utils.app.cli import build_app_subparser
from utils.build.cli import build_subparsers
from utils.clean.cli import build_clean_subparser
from utils.doctor.cli import build_doctor_subparser
from utils.gitflat.cli import build_flatten_subparser, build_restore_flat_subparser
from utils.icons.cli import build_icons_subparser
from utils.keys.cli import build_keys_subparser
from utils.setup.cli import build_setup_subparser
from utils.update.cli import build_update_subparser


def cmd_clear(_: argparse.Namespace) -> int:
    # Shell out so the console buffer is really wiped, Windows conhost included.
    os.system("cls" if os.name == "nt" else "clear")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=CTRL_NAME,
        description=(
            "native-mirror: one slim native shell per platform, each a window holding the "
            "platform's own webview, pointed at a URL baked in at build time."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "build and run:\n"
            f"  {CTRL_NAME} dev windows https://example.com\n"
            f"  {CTRL_NAME} build android https://example.com\n"
            f"  {CTRL_NAME} build android example --format aab\n"
            f"  {CTRL_NAME} build all example\n"
            f"  {CTRL_NAME} publish myket            what one store takes, signed with its key\n"
            "\n"
            "apps (a URL needs no declaring; apps.json is for products you ship):\n"
            f"  {CTRL_NAME} app list | show <id> | add <id> <url> | remove <id> | default <id>\n"
            "\n"
            "housekeeping:\n"
            f"  {CTRL_NAME} list                     platforms, and what this OS can build\n"
            f"  {CTRL_NAME} doctor [platform]        what is missing, and how to fix it\n"
            f"  {CTRL_NAME} icons build [app]        fan one PNG out to every platform\n"
            f"  {CTRL_NAME} keys                     the Android signing keys\n"
            f"  {CTRL_NAME} clean [platform|all]     remove dist/ and .generated/\n"
            f"  {CTRL_NAME} clear (cls)              clear the terminal\n"
            "\n"
            "docs: __docs__/design.md, app.md, platforms.md, signing.md, features.md"
        ),
    )
    sub = parser.add_subparsers(dest="command")

    build_setup_subparser(sub)
    build_subparsers(sub)
    build_app_subparser(sub)
    build_doctor_subparser(sub)
    build_icons_subparser(sub)
    build_keys_subparser(sub)
    build_clean_subparser(sub)
    build_update_subparser(sub)
    build_flatten_subparser(sub)
    build_restore_flat_subparser(sub)

    entry = sub.add_parser("clear", aliases=["cls"], help="clear the terminal")
    entry.set_defaults(func=cmd_clear)
    return parser


REPL_HINT = (
    f"{CTRL_NAME}> (setup <url> | build <platform> | publish <store> | dev <platform> | status | list | "
    "doctor | app | icons | keys | clean | update | clear | quit)"
)


def _repl() -> int:
    parser = build_parser()
    echo(REPL_HINT)
    while True:
        try:
            line = input(f"{CTRL_NAME}> ").strip()
        except (EOFError, KeyboardInterrupt):
            echo("")
            return 0
        if not line:
            continue
        if line.lower() in {"quit", "exit", "q"}:
            return 0
        try:
            args = parser.parse_args(line.split())
        except SystemExit:
            continue
        if not getattr(args, "func", None):
            parser.print_help()
            continue
        try:
            code = args.func(args)
            if args.func is cmd_clear:
                echo(REPL_HINT)
            elif code:
                echo(f"(exit {code})")
        except SystemExit as exc:
            if exc.code not in (0, None):
                echo(str(exc.code) if isinstance(exc.code, int) else str(exc))
        except KeyboardInterrupt:
            echo("")


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv:
        return _repl()
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "func", None):
        parser.print_help()
        return 2
    return int(args.func(args) or 0)


if __name__ == "__main__":
    raise SystemExit(main())
