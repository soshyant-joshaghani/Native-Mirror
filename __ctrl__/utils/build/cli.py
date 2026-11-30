"""`build` and `dev`: the two verbs the whole tool exists for.

    build <platform|all> [url] [options]
    dev   <platform>     [url] [options]

The app comes from __ctrl__/static/app.json, so neither verb needs to be told what it is
building. A URL may still be given to point one build somewhere else — a staging host,
usually — without touching the configuration.

`build` produces an artifact in dist/. `dev` does the same with the inspector on, then
launches it — on the device, the emulator, the simulator, or this desktop.
"""

from __future__ import annotations

import argparse

from lib.config import (
    App,
    buildable_here,
    get_platform,
    load_platforms,
    platform_ids,
    require_buildable,
    resolve_app,
)
from lib.shell import CTRL_NAME, die, echo
from utils.build import android, ios, linux, macos, windows
from utils.build.common import Target

MODULES = {
    "windows": windows,
    "android": android,
    "linux": linux,
    "macos": macos,
    "ios": ios,
}

# Fields with a flag of their own. Everything else goes through --set.
OVERRIDE_FLAGS = {
    "name": "--name",
    "version": "--version",
    "version_code": "--version-code",
    "bundle_id": "--bundle-id",
}


def _add_shared(parser: argparse.ArgumentParser, *, dev: bool) -> None:
    parser.add_argument(
        "platform",
        help=("platform: " + ", ".join(platform_ids())) + ("" if dev else ", or all"),
    )
    parser.add_argument(
        "url",
        nargs="?",
        help="mirror this URL for this build only; omit to use the configured one",
    )
    parser.add_argument("--format", dest="fmt", help="artifact format (see list)")
    parser.add_argument("--keep", action="store_true", help="do not wipe .generated first")
    parser.add_argument(
        "--render",
        action="store_true",
        help="write the generated config and stop, without compiling anything",
    )
    parser.add_argument(
        "--maven-mirror",
        dest="maven_mirror",
        action="append",
        default=[],
        metavar="URL",
        help=(
            "Android: a Maven repository to try before Google's, for machines that "
            "cannot reach dl.google.com (repeatable)"
        ),
    )

    overrides = parser.add_argument_group("overrides for this run only")
    overrides.add_argument("--name", help="app name")
    overrides.add_argument("--version", help="version, e.g. 0.2.0")
    overrides.add_argument("--version-code", dest="version_code", help="Android/iOS build number")
    overrides.add_argument("--bundle-id", dest="bundle_id", help="applicationId / CFBundleIdentifier")
    overrides.add_argument(
        "--set",
        action="append",
        default=[],
        metavar="KEY=VALUE",
        help="any other app field, e.g. --set devtools=true (repeatable)",
    )

    signing = parser.add_argument_group("signing and devices")
    signing.add_argument(
        "--key",
        help=(
            "Android: which signing key - sideload, play, or debug. Default: the key "
            "SIGN_KEY names if its keystore exists, else the debug key with a warning. "
            "See `keys`"
        ),
    )
    signing.add_argument("--keystore", help="Android: a keystore file, instead of one from safe/")
    signing.add_argument(
        "--keystore-pass",
        dest="keystore_pass",
        help="Android: keystore password (normally KEYSTORE_PASSWORD_<KEY> in __ctrl__/.env)",
    )
    signing.add_argument("--key-alias", dest="key_alias", help="Android: key alias, with --keystore")
    signing.add_argument("--team", help="Apple: development team id")
    signing.add_argument("--codesign", help="macOS: signing identity")
    signing.add_argument("--device", help="Android serial, or iOS simulator/device name")


def _overrides(args: argparse.Namespace) -> dict:
    out: dict = {field: getattr(args, field, None) for field in OVERRIDE_FLAGS}
    for item in getattr(args, "set", []) or []:
        key, sep, value = item.partition("=")
        if not sep:
            raise die(f"--set wants KEY=VALUE, got {item!r}")
        key = key.strip().replace("-", "_")
        if key in OVERRIDE_FLAGS:
            raise die(f"--set {key}=… has its own flag: {OVERRIDE_FLAGS[key]}")
        out[key] = value.strip()
    return out


def _make_target(app: App, platform: dict, args: argparse.Namespace, *, dev: bool) -> Target:
    fmt = args.fmt or platform["formats"][0]
    return Target(
        app=app,
        platform=platform,
        dev=dev,
        fmt=fmt,
        key=args.key,
        keystore=args.keystore,
        keystore_pass=args.keystore_pass,
        key_alias=args.key_alias,
        team=args.team,
        codesign=args.codesign,
        device=args.device,
        keep=args.keep,
        maven_mirrors=tuple(getattr(args, "maven_mirror", []) or []),
        url_override=bool(args.url),
        render_only=getattr(args, "render", False),
    )


def _platforms_for(args: argparse.Namespace, *, dev: bool) -> list[dict]:
    if args.platform.lower() == "all":
        if dev:
            raise die("dev runs one platform at a time. Pick one: " + ", ".join(platform_ids()))
        here = [item for item in load_platforms() if buildable_here(item)]
        if not here:
            raise die("no platform in platforms.json can be built on this OS")
        return here
    return [get_platform(args.platform)]


def cmd_build(args: argparse.Namespace) -> int:
    app = resolve_app(args.url, _overrides(args))
    platforms = _platforms_for(args, dev=False)
    failures: list[str] = []

    for platform in platforms:
        if len(platforms) > 1 and not buildable_here(platform):
            continue
        # --render compiles nothing, so it works for every platform from any OS: it is
        # how you read what a macOS or iOS build would bake in without owning a Mac.
        if not args.render:
            require_buildable(platform, "build")
        target = _make_target(app, platform, args, dev=False)
        try:
            MODULES[platform["id"]].build(target)
        except SystemExit as exc:
            if len(platforms) == 1:
                raise
            failures.append(f"{platform['id']}: {exc}")

    if failures:
        echo("")
        echo("  some platforms failed:")
        for line in failures:
            echo(f"    {line}")
        return 1
    return 0


def cmd_dev(args: argparse.Namespace) -> int:
    app = resolve_app(args.url, _overrides(args))
    platform = _platforms_for(args, dev=True)[0]
    require_buildable(platform, "run")
    MODULES[platform["id"]].dev(_make_target(app, platform, args, dev=True))
    return 0


def cmd_list(_: argparse.Namespace) -> int:
    from lib.shell import host_os

    here = host_os()
    echo("")
    echo(f"  platforms  (this machine is {here})")
    echo("")
    echo(f"  {'id':<9} {'status':<9} {'formats':<10} {'here':<5} client")
    echo(f"  {'-' * 9} {'-' * 9} {'-' * 10} {'-' * 5} {'-' * 34}")
    for item in load_platforms():
        ok = "yes" if buildable_here(item) else "no"
        formats = ",".join(item["formats"])
        echo(
            f"  {item['id']:<9} {item['status']:<9} {formats:<10} {ok:<5} "
            f"{item['window']} + {item['webview']}"
        )
    echo("")
    echo(f"  {CTRL_NAME} doctor <platform>   what a platform needs")
    echo(f"  {CTRL_NAME} app                 what this kit is configured to build")
    echo("")
    return 0


def build_subparsers(sub: argparse._SubParsersAction) -> None:
    parser = sub.add_parser(
        "build",
        help="build an app for a platform into dist/",
        description="Build an artifact. Use `all` for every platform this OS can build.",
        epilog=(
            f"  {CTRL_NAME} build windows https://example.com\n"
            f"  {CTRL_NAME} build android example --format aab\n"
            f"  {CTRL_NAME} build all example\n"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    _add_shared(parser, dev=False)
    parser.set_defaults(func=cmd_build)

    parser = sub.add_parser(
        "dev",
        help="build with the inspector on, then launch it",
        description="Build and run. Devtools are on whatever the app config says.",
        epilog=(
            f"  {CTRL_NAME} dev windows https://example.com\n"
            f"  {CTRL_NAME} dev android example\n"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    _add_shared(parser, dev=True)
    parser.set_defaults(func=cmd_dev)

    parser = sub.add_parser("list", help="the platforms and whether this OS can build them")
    parser.set_defaults(func=cmd_list)
