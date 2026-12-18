"""`build` and `dev`: the two verbs the whole tool exists for.

    build   <platform|all> [url] [options]
    dev     <platform>     [url] [options]
    publish <store>        [url] [options]

The app comes from __ctrl__/static/app.json, so neither verb needs to be told what it is
building. A URL may still be given to point one build somewhere else — a staging host,
usually — without touching the configuration.

`build` produces an artifact in dist/. `dev` does the same with the inspector on, then
launches it — on the device, the emulator, the simulator, or this desktop. `publish`
builds what one store takes (static/stores.json): its format, signed with its key, in a
folder of its own, with the store entry's `app` fields and, when it says so, the copy's
extensions/. `build --store` and `dev --store` build a store's variant in the usual format.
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
from lib.stores import get_store, store_ids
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
    _add_url(parser)
    parser.add_argument("--format", dest="fmt", help="artifact format (see list)")
    _add_compile_options(parser)
    signing = _add_overrides_and_signing(parser)
    signing.add_argument(
        "--key",
        help=(
            "Android: which signing key - sideload, play, or debug. Default: the key "
            "SIGN_KEY names if its keystore exists, else the debug key with a warning. "
            "See `keys`"
        ),
    )
    signing.add_argument("--device", help="Android serial, or iOS simulator/device name")
    parser.add_argument(
        "--store",
        help=(
            "build this store's variant (stores.json): its `app` fields, its extensions, its MirrorStore id; "
            "the format and key stay this command's"
        ),
    )


def _add_url(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "url",
        nargs="?",
        help="mirror this URL for this build only; omit to use the configured one",
    )


def _add_compile_options(parser: argparse.ArgumentParser) -> None:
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


def _add_overrides_and_signing(parser: argparse.ArgumentParser) -> argparse._ArgumentGroup:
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
    signing.add_argument("--keystore", help="Android: a keystore file, instead of one from safe/")
    signing.add_argument(
        "--keystore-pass",
        dest="keystore_pass",
        help="Android: keystore password (normally KEYSTORE_PASSWORD_<KEY> in __ctrl__/.env)",
    )
    signing.add_argument("--key-alias", dest="key_alias", help="Android: key alias, with --keystore")
    signing.add_argument("--team", help="Apple: development team id")
    signing.add_argument("--codesign", help="macOS: signing identity")
    return signing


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


def _make_target(
    app: App, platform: dict, args: argparse.Namespace, *, dev: bool,
    fmt: str | None = None, key: str | None = None, store: str = "", extensions: bool = False,
) -> Target:
    fmt = fmt or getattr(args, "fmt", None) or platform["formats"][0]
    return Target(
        app=app,
        platform=platform,
        dev=dev,
        fmt=fmt,
        key=key or getattr(args, "key", None),
        keystore=args.keystore,
        keystore_pass=args.keystore_pass,
        key_alias=args.key_alias,
        team=args.team,
        codesign=args.codesign,
        device=getattr(args, "device", None),
        keep=args.keep,
        maven_mirrors=tuple(getattr(args, "maven_mirror", []) or []),
        url_override=bool(args.url),
        render_only=getattr(args, "render", False),
        store=store,
        extensions=extensions,
    )


def _store_variant(args: argparse.Namespace) -> tuple[str, dict]:
    """(store id, entry) for `--store`, or ("", {}) for a plain build."""
    if not getattr(args, "store", None):
        return "", {}
    return get_store(args.store)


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
    store_id, store = _store_variant(args)
    app = resolve_app(args.url, _overrides(args), store.get("app"))
    platforms = _platforms_for(args, dev=False)
    failures: list[str] = []

    for platform in platforms:
        if len(platforms) > 1 and not buildable_here(platform):
            continue
        # --render compiles nothing, so it works for every platform from any OS: it is
        # how you read what a macOS or iOS build would bake in without owning a Mac.
        if not args.render:
            require_buildable(platform, "build")
        target = _make_target(
            app, platform, args, dev=False, store=store_id, extensions=store.get("extensions", False)
        )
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
    store_id, store = _store_variant(args)
    app = resolve_app(args.url, _overrides(args), store.get("app"))
    platform = _platforms_for(args, dev=True)[0]
    require_buildable(platform, "run")
    target = _make_target(
        app, platform, args, dev=True, store=store_id, extensions=store.get("extensions", False)
    )
    MODULES[platform["id"]].dev(target)
    return 0


def cmd_publish(args: argparse.Namespace) -> int:
    store_id, store = get_store(args.store)
    wanted = [get_platform(name)["id"] for name in args.platform] or list(store["platforms"])
    for name in wanted:
        if name not in store["platforms"]:
            raise die(f"{store['label']} takes no {name} build. It takes: {', '.join(store['platforms'])}")
    app = resolve_app(args.url, _overrides(args), store.get("app"))

    platforms = []
    for name in wanted:
        platform = get_platform(name)
        if args.render or buildable_here(platform):
            platforms.append(platform)
        elif args.platform:
            require_buildable(platform, "build")
        else:
            echo(f"  {platform['label']}: not on this OS, run it on {' or '.join(platform['hosts'])}")
    if not platforms:
        raise die(f"nothing for {store['label']} can be built on this OS")

    for platform in platforms:
        entry = store["platforms"][platform["id"]]
        key = None
        if platform["id"] == "android":
            # A store upload is never signed with the debug key by accident.
            key = "debug" if args.debug_key else entry["key"]
        target = _make_target(
            app, platform, args, dev=False, fmt=entry["format"], key=key, store=store_id,
            extensions=store.get("extensions", False),
        )
        MODULES[platform["id"]].build(target)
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

    parser = sub.add_parser(
        "publish",
        help="build what one store takes: its format, signed with its key",
        description="Build the store's artifacts into dist/<app>/<store>/. Stores: " + ", ".join(store_ids()),
        epilog=(
            f"  {CTRL_NAME} publish myket\n"
            f"  {CTRL_NAME} publish google-play\n"
            f"  {CTRL_NAME} publish steam --platform windows\n"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("store", help="the store to build for")
    _add_url(parser)
    parser.add_argument(
        "--platform", action="append", default=[], metavar="NAME",
        help="only this platform of the store (repeatable); default: every one this OS can build",
    )
    parser.add_argument(
        "--debug-key", dest="debug_key", action="store_true",
        help="Android: sign with the debug key, to try the package; no store accepts it",
    )
    _add_compile_options(parser)
    _add_overrides_and_signing(parser)
    parser.set_defaults(func=cmd_publish)

    parser = sub.add_parser("list", help="the platforms and whether this OS can build them")
    parser.set_defaults(func=cmd_list)
