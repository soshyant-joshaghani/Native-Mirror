"""`update`: pull the kit's own source from upstream, keeping what you configured.

    native-mirror-ctrl update --check     what would change, touching nothing
    native-mirror-ctrl update             do it
    native-mirror-ctrl update --ref v2    a branch or tag instead of master

`static/app.json` and `static/icon.png` are yours: an update never writes to them, and
never deletes them. Everything else is the kit, and is replaced from
https://github.com/soshyant-joshaghani/Native-Mirror.
"""

from __future__ import annotations

import argparse
from pathlib import Path

from lib import kit
from lib.shell import CTRL_NAME, die, echo


def cmd_update(args: argparse.Namespace) -> int:
    lock = kit.load_lock()
    ref = args.ref or lock.get("ref") or kit.DEFAULT_REF

    echo("")
    echo(f"  this mirror: {kit.describe_lock(lock)}")
    echo(f"  upstream:    https://github.com/{kit.REPO}  ({ref})")
    echo("")

    meta = kit.resolve_ref(ref)
    with kit.temporary() as workspace:
        upstream = kit.download(ref, Path(workspace))
        plan = kit.make_plan(upstream, lock)
        kit.report(plan)

        if plan.edited and not args.force:
            echo("")
            raise die(
                f"{len(plan.edited)} kit file(s) were changed in this mirror.\n"
                "       An update would overwrite them. Either keep them and skip the\n"
                "       update, or take upstream's copy and lose yours:\n"
                f"         {CTRL_NAME} update --force\n"
                "       (a copy of anything overwritten is kept under "
                "__ctrl__/.update-backup/)"
            )

        if args.check:
            echo("")
            echo(f"  nothing written. To apply:  {CTRL_NAME} update")
            echo("")
            return 0

        if not plan.touches_anything and not (plan.edited and args.force):
            # Still refresh the lock: the ref or the commit it points at may have moved.
            kit.write_lock(ref, meta, upstream)
            echo("")
            echo("  already up to date")
            echo("")
            return 0

        backup = kit.apply_plan(upstream, plan, force=args.force)
        kit.write_lock(ref, meta, upstream)

    echo("")
    echo(f"  updated to {ref} @ {(meta.get('sha') or '?')[:7]}")
    if backup is not None:
        echo(f"  replaced files backed up in {backup}")
    echo("")
    echo("  your app.json and icon.png were not touched. Next:")
    echo(f"    {CTRL_NAME} setup        re-validate and regenerate the icons")
    echo(f"    {CTRL_NAME} doctor       check the toolchains the new version wants")
    echo("")
    return 0


def build_update_subparser(sub: argparse._SubParsersAction) -> None:
    parser = sub.add_parser(
        "update",
        help="pull the kit from upstream, keeping your app.json and icon",
        description=(
            "Replaces the kit's own files from GitHub. Your static/app.json and "
            "static/icon.png, your dist/, your safe/ and anything generated are left "
            "alone. A file you changed yourself stops the update until you pass --force."
        ),
        epilog=(
            f"  {CTRL_NAME} update --check\n"
            f"  {CTRL_NAME} update\n"
            f"  {CTRL_NAME} update --ref v1.2\n"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--ref", help="branch or tag (default: whatever kit.lock.json says, else master)")
    parser.add_argument(
        "--check", action="store_true", help="report what would change and write nothing"
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="overwrite kit files that were changed in this mirror",
    )
    parser.set_defaults(func=cmd_update)
