"""`flatten` / `restore-flat` — rewrite this repository's history to a single root.

    flatten --yes       one orphan "__init__" commit, then force-push
    restore-flat        in another clone: fetch + reset --hard origin/<branch>

Ported from xerxes-ctrl, minus its SSH half: this kit has no servers to restore.

Why a kit wants this: Native-Mirror is distributed by copying, and every copy carries the
whole history in its tarball. Flattening keeps that download small and stops old drafts
of a project's icon or URL travelling with the kit forever.

**This destroys history, locally and on the remote.** Every other clone must then
`restore-flat` instead of pulling — a plain `git pull` after a flatten tries to merge two
unrelated roots.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

from lib.paths import ROOT
from lib.shell import CTRL_NAME

COMMIT_MSG = "__init__"
ORPHAN_TMP = "__flatten_tmp__"


def _git(args: list[str], *, cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args], cwd=cwd or ROOT, text=True, capture_output=True, check=False
    )


def _git_out(args: list[str]) -> str:
    proc = _git(args)
    if proc.returncode != 0:
        raise RuntimeError((proc.stderr or proc.stdout or "").strip() or f"git {args[0]} failed")
    return (proc.stdout or "").strip()


def _ensure_repo() -> None:
    if not (ROOT / ".git").exists():
        raise SystemExit(f"error: not a git repo: {ROOT}")
    inside = _git(["rev-parse", "--is-inside-work-tree"])
    if inside.returncode != 0 or inside.stdout.strip() != "true":
        raise SystemExit(f"error: not a git work tree: {ROOT}")


def _is_dirty() -> bool:
    return bool((_git(["status", "--porcelain"]).stdout or "").strip())


def _current_branch() -> str:
    branch = _git_out(["rev-parse", "--abbrev-ref", "HEAD"])
    if not branch or branch == "HEAD":
        raise SystemExit("error: detached HEAD — checkout a branch first")
    return branch


def cmd_flatten(args: argparse.Namespace) -> int:
    if not args.yes:
        print(
            "error: flatten rewrites history and force-pushes.\n"
            f"  Re-run with:  {CTRL_NAME} flatten --yes\n"
            "  Optional:     --allow-dirty   --force  (plain --force instead of "
            "--force-with-lease)",
            file=sys.stderr,
        )
        return 2

    _ensure_repo()

    if _is_dirty() and not args.allow_dirty:
        print(
            "error: working tree is dirty. Commit or stash first, or pass --allow-dirty\n"
            "  (dirty files are then included in the new __init__ root commit).",
            file=sys.stderr,
        )
        return 1

    try:
        branch = _current_branch()
        old_sha = _git_out(["rev-parse", "HEAD"])
    except (RuntimeError, SystemExit) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    print("=" * 60)
    print(f"WARNING: flatten will rewrite {ROOT}")
    print(f"  branch:     {branch}")
    print(f"  old HEAD:   {old_sha}")
    print(f"  new commit: {COMMIT_MSG!r} (orphan root)")
    print(f"  push:       {'--force' if args.force else '--force-with-lease'} origin/{branch}")
    print("=" * 60)

    for step in (
        ["checkout", "--orphan", ORPHAN_TMP],
        ["add", "-A"],
        ["commit", "-m", COMMIT_MSG],
        ["branch", "-M", branch],
    ):
        proc = _git(step)
        if proc.returncode != 0:
            err = (proc.stderr or proc.stdout or "").strip()
            print(f"error: git {' '.join(step)} failed:\n{err}", file=sys.stderr)
            print(
                f"\nRecovery: the old tip was {old_sha} (see: git reflog)\n"
                f"  If stuck on {ORPHAN_TMP}: git checkout -f {branch}",
                file=sys.stderr,
            )
            return 1
        out = (proc.stdout or "").strip()
        if out:
            print(out)

    push = ["push", "--force" if args.force else "--force-with-lease", "origin", branch]
    proc = _git(push)
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "").strip()
        print(f"error: git {' '.join(push)} failed:\n{err}", file=sys.stderr)
        print(
            f"\nLocal history is already flattened (old tip {old_sha}).\n"
            f"  Retry:  git push --force-with-lease origin {branch}\n"
            f"  Or:     {CTRL_NAME} flatten --yes --force",
            file=sys.stderr,
        )
        return 1
    print((proc.stdout or proc.stderr or "").strip() or f"pushed origin/{branch}")

    try:
        new_sha = _git_out(["rev-parse", "HEAD"])
        last = _git_out(["log", "-1", "--oneline"])
    except RuntimeError:
        new_sha, last = "?", ""
    print()
    print(f"Flattened: {old_sha[:12]} -> {new_sha}")
    if last:
        print(f"  {last}")
    print()
    print("  Other clones of THIS repository:")
    print(f"    {CTRL_NAME} restore-flat        (a plain `git pull` would try to merge two roots)")
    print("  Copies of the kit inside a project (a mirror/ folder) are not git clones:")
    print(f"    {CTRL_NAME} update              pulls the new tarball, keeps app.json + icon")
    return 0


def cmd_restore_flat(args: argparse.Namespace) -> int:
    try:
        _ensure_repo()
        branch = args.branch or _current_branch()
    except SystemExit as exc:
        print(exc, file=sys.stderr)
        return 1
    except RuntimeError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    if _is_dirty() and not args.yes:
        print(
            "error: working tree is dirty; restore-flat discards local changes.\n"
            f"  Re-run with:  {CTRL_NAME} restore-flat --yes",
            file=sys.stderr,
        )
        return 1

    print(f"[restore-flat] {ROOT} -> origin/{branch}")
    for step in (["fetch", "origin"], ["reset", "--hard", f"origin/{branch}"]):
        proc = _git(step)
        if proc.returncode != 0:
            err = (proc.stderr or proc.stdout or "").strip()
            print(f"error: git {' '.join(step)} failed:\n{err}", file=sys.stderr)
            return 1
        out = (proc.stdout or proc.stderr or "").strip()
        if out:
            print(out)

    try:
        print(_git_out(["log", "-1", "--oneline"]))
    except RuntimeError:
        pass
    return 0


def build_flatten_subparser(sub: argparse._SubParsersAction) -> None:
    parser = sub.add_parser(
        "flatten",
        help="rewrite git history to a single __init__ commit and force-push",
        description=(
            "Replaces this repository's history with one orphan commit and force-pushes "
            "it. Destroys history on the remote as well. A copy of the kit inside a "
            "project is not a clone and is unaffected: it pulls with `update`."
        ),
        epilog=(
            f"  {CTRL_NAME} flatten --yes\n"
            f"  {CTRL_NAME} flatten --yes --allow-dirty --force\n"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--yes", action="store_true", help="required: confirms the rewrite")
    parser.add_argument(
        "--allow-dirty",
        dest="allow_dirty",
        action="store_true",
        help="include uncommitted changes in the new root commit",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="git push --force instead of --force-with-lease",
    )
    parser.set_defaults(func=cmd_flatten)


def build_restore_flat_subparser(sub: argparse._SubParsersAction) -> None:
    parser = sub.add_parser(
        "restore-flat",
        help="in another clone: fetch + reset --hard origin/<branch>",
        description=(
            "What to run in a second clone after someone flattened. A plain `git pull` "
            "would try to merge two unrelated roots."
        ),
    )
    parser.add_argument("--yes", action="store_true", help="discard local changes")
    parser.add_argument("--branch", help="branch to reset to (default: the current one)")
    parser.set_defaults(func=cmd_restore_flat)
