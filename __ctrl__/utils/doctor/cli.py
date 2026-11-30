"""`doctor`: what each platform needs, and what this machine is missing.

Reports only. Nothing here installs anything — the fix is printed so you can read it
before running it.
"""

from __future__ import annotations

import argparse

from lib.config import buildable_here, get_platform, load_platforms
from lib.shell import CTRL_NAME, echo, host_os
from utils.build.cli import MODULES

TICK = "ok  "
CROSS = "MISS"


def _report(platform: dict) -> bool:
    module = MODULES[platform["id"]]
    echo("")
    echo(f"  {platform['label']}  ({platform['window']} + {platform['webview']}, {platform['language']})")

    if not buildable_here(platform):
        hosts = ", ".join(platform.get("hosts", []))
        echo(f"    -- builds on {hosts}; this machine is {host_os()}")
        return True

    rows = module.doctor()
    width = max((len(label) for _, label, _ in rows), default=10)
    all_ok = True
    for ok, label, detail in rows:
        echo(f"    [{TICK if ok else CROSS}] {label:<{width}}  {detail}")
        all_ok = all_ok and ok
    if platform.get("status") != "ready":
        echo(f"    -- status: {platform['status']} (written, never compiled here)")
    return all_ok


def cmd_doctor(args: argparse.Namespace) -> int:
    platforms = [get_platform(args.platform)] if args.platform else load_platforms()
    missing = [platform["id"] for platform in platforms if not _report(platform)]
    echo("")
    if missing:
        echo(f"  {', '.join(missing)}: see the MISS line(s) above for the fix.")
    else:
        echo(f"  ready. Try: {CTRL_NAME} dev windows https://example.com")
    echo("")
    # Reporting is the job, and it succeeded. A missing SDK is news, not a failure of
    # this command — and a non-zero exit here would make the launcher claim it crashed.
    return 0


def build_doctor_subparser(sub: argparse._SubParsersAction) -> None:
    parser = sub.add_parser(
        "doctor",
        help="what a platform needs, and what is missing here",
        description="Checks toolchains and SDKs. Installs nothing.",
    )
    parser.add_argument("platform", nargs="?", help="one platform; omit for all of them")
    parser.set_defaults(func=cmd_doctor)
