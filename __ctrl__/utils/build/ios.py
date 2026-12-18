"""The iOS client: clang over one .m file, assembled into a .app by hand.

xcodebuild wants a project file, so this skips it: clang compiles against the iOS SDK,
actool compiles the icons, and the bundle is a directory with a known shape. A device
build is signed with codesign and zipped into an .ipa.

Untested — see platforms.json.
"""

from __future__ import annotations

import json
import plistlib
import shutil
import zipfile
from pathlib import Path

from lib import icons
from lib.config import parse_color
from lib.render import c_string, render_file, xml_text
from lib.shell import capture, die, echo, run, which
from utils.build.common import (
    APPLE_SHARED,
    Target,
    apple_sources,
    base_values,
    devtools_on,
    extension_config,
    rendered,
    report,
    user_agent,
)

XCODE_HINT = "Install Xcode from the App Store, then:  sudo xcode-select -s /Applications/Xcode.app"

ORIENTATIONS = {
    "any": [
        "UIInterfaceOrientationPortrait",
        "UIInterfaceOrientationLandscapeLeft",
        "UIInterfaceOrientationLandscapeRight",
    ],
    "portrait": ["UIInterfaceOrientationPortrait"],
    "landscape": [
        "UIInterfaceOrientationLandscapeLeft",
        "UIInterfaceOrientationLandscapeRight",
    ],
}

MIN_IOS = "14.0"


def _host_array(hosts: list[str]) -> str:
    items = hosts or [""]
    return "{ " + ", ".join(f'"{c_string(host)}"' for host in items) + " }"


def _values(target: Target) -> dict[str, object]:
    app = target.app
    values = base_values(target)

    domains = "\n".join(
        f"        <string>applinks:{xml_text(host)}</string>" for host in app.deep_link_hosts
    ) or "        <!-- no deep_link_hosts set for this app -->"

    values.update(
        {
            "app_name_c": c_string(app.name),
            "app_name_xml": xml_text(app.name),
            "url_c": c_string(app.url),
            "internal_hosts_c": _host_array(app.internal_hosts),
            "external_hosts_c": _host_array(app.external_hosts),
            "devtools": 1 if devtools_on(target) else 0,
            "zoom": 1 if app.zoom else 0,
            "fullscreen": 1 if app.fullscreen else 0,
            "push": 1 if app.push else 0,
            "has_user_agent": 1 if user_agent(target) else 0,
            "user_agent_suffix": c_string(user_agent(target)),
            "extension_config_c": c_string(extension_config(target)),
            "orientations_plist": "\n".join(
                f"        <string>{name}</string>" for name in ORIENTATIONS[app.orientation]
            ),
            "fullscreen_plist": "true" if app.fullscreen else "false",
            "associated_domains": domains,
            "push_entitlement": (
                "    <key>aps-environment</key>\n    <string>production</string>"
                if app.push
                else "    <!-- push is off for this app -->"
            ),
        }
    )
    return values


def _prepare(target: Target) -> Path:
    generated = target.fresh_generated()
    values = _values(target)
    render_file(target.source / "mirror_config.h.tmpl", generated / "mirror_config.h", values)
    render_file(target.source / "Info.plist.tmpl", generated / "Info.plist", values)
    render_file(
        target.source / "entitlements.plist.tmpl", generated / "entitlements.plist", values
    )
    apple_sources(target, generated)
    icons.copy_tree(
        icons.ensure(
            "ios", target.app.icon, background=target.app.icon_background, app_id=target.app.id
        ),
        generated,
    )
    _launch_color(target, generated)
    return generated


def _launch_color(target: Target, generated: Path) -> None:
    """The colour of the launch screen (`LaunchBackground` in Info.plist), for light and dark."""

    def entry(mode: str, **appearance: object) -> dict[str, object]:
        red, green, blue = parse_color(target.app.colors[mode]["background"])
        components = {"red": f"0x{red:02X}", "green": f"0x{green:02X}", "blue": f"0x{blue:02X}", "alpha": "1.000"}
        return {"idiom": "universal", "color": {"color-space": "srgb", "components": components}, **appearance}

    folder = generated / "Assets.xcassets" / "LaunchBackground.colorset"
    folder.mkdir(parents=True, exist_ok=True)
    contents = {
        "colors": [entry("light"), entry("dark", appearances=[{"appearance": "luminosity", "value": "dark"}])],
        "info": {"author": "xcode", "version": 1},
    }
    (folder / "Contents.json").write_text(json.dumps(contents, indent=2) + "\n", encoding="utf-8")


def _sdk(device: bool) -> str:
    return "iphoneos" if device else "iphonesimulator"


def _compile_icons(target: Target, generated: Path, bundle: Path, device: bool) -> None:
    """actool compiles Assets.xcassets into the Assets.car an iOS bundle needs, and tells
    us (in a partial plist) which icon keys to add to Info.plist."""
    if which("actool") is None and not capture(["xcrun", "--find", "actool"]):
        echo("[ios] actool not found; the app will have no icon")
        return

    partial = generated / "icons-partial.plist"
    run(
        [
            "xcrun", "actool",
            "--output-format", "human-readable-text",
            "--app-icon", "AppIcon",
            "--output-partial-info-plist", str(partial),
            "--target-device", "iphone",
            "--minimum-deployment-target", MIN_IOS,
            "--platform", _sdk(device),
            "--compile", str(bundle),
            str(generated / "Assets.xcassets"),
        ],
        check=False,
    )
    if not partial.is_file():
        return

    # Merge actool's keys into the bundle's Info.plist, which is what Xcode would do.
    plist_path = bundle / "Info.plist"
    with plist_path.open("rb") as handle:
        info = plistlib.load(handle)
    with partial.open("rb") as handle:
        info.update(plistlib.load(handle))
    with plist_path.open("wb") as handle:
        plistlib.dump(info, handle)


def build(target: Target) -> Path:
    target.check()
    target.banner()

    generated = _prepare(target)
    if target.render_only:
        rendered(target)
        return generated

    if not capture(["xcrun", "--version"]):
        raise die(f"xcrun not found.\n       {XCODE_HINT}")

    # A device build (and therefore an .ipa) needs signing; a simulator build does not.
    device = target.fmt == "ipa" or bool(target.team)
    sdk = _sdk(device)
    sdk_path = capture(["xcrun", "--sdk", sdk, "--show-sdk-path"])
    if not sdk_path:
        raise die(f"the {sdk} SDK is not installed.\n       {XCODE_HINT}")

    out = target.fresh_out()
    bundle = out / f"{target.app.product}.app"
    if bundle.exists():
        shutil.rmtree(bundle)
    bundle.mkdir(parents=True)

    arch = "arm64"
    sources, frameworks = apple_sources(target, generated)
    version_flag = (
        f"-miphoneos-version-min={MIN_IOS}"
        if device
        else f"-mios-simulator-version-min={MIN_IOS}"
    )
    flags = [
        "-ObjC",
        "-fobjc-arc",
        "-fmodules",
        "-isysroot",
        sdk_path,
        "-arch",
        arch,
        version_flag,
        f"-I{generated}",
        f"-I{APPLE_SHARED}",
        *(part for name in frameworks for part in ("-framework", name)),
        "-framework",
        "UIKit",
        "-framework",
        "WebKit",
        "-framework",
        "Foundation",
    ]
    flags += ["-g", "-O0"] if target.dev else ["-O2", "-DNDEBUG"]

    executable = bundle / target.app.product
    run(
        [
            "xcrun", "clang", *flags, str(target.source / "mirror.m"), *(str(path) for path in sources),
            "-o", str(executable),
        ],
        cwd=target.source,
    )
    if not executable.is_file():
        raise die("clang reported success but produced no executable")
    executable.chmod(0o755)

    shutil.copy2(generated / "Info.plist", bundle / "Info.plist")
    _compile_icons(target, generated, bundle, device)

    if device:
        _sign(target, generated, bundle)
    if target.fmt == "ipa":
        return _ipa(target, bundle)

    report(target, bundle)
    if not device:
        echo("  this is a simulator build; for a device:  --format ipa --team <team-id>")
        echo("")
    return bundle


def _sign(target: Target, generated: Path, bundle: Path) -> None:
    if not target.team and not target.codesign:
        raise die(
            "a device build has to be signed.\n"
            "       Pass --team <team-id>, or --codesign \"Apple Development: …\".\n"
            "       Team ids:  xcrun security find-identity -v -p codesigning"
        )
    identity = target.codesign
    if not identity:
        found = [
            line
            for line in capture(["security", "find-identity", "-v", "-p", "codesigning"]).splitlines()
            if "Apple Development" in line or "iPhone Developer" in line
        ]
        if not found:
            raise die(
                "no iOS signing identity in the keychain.\n"
                "       Add one in Xcode > Settings > Accounts, or pass --codesign."
            )
        identity = found[0].split('"')[1] if '"' in found[0] else found[0].strip()

    profile = next(iter(sorted((target.source / "profiles").glob("*.mobileprovision"))), None)
    if profile is not None:
        shutil.copy2(profile, bundle / "embedded.mobileprovision")
        echo(f"[ios] provisioning profile: {profile.name}")
    else:
        echo(
            "[ios] no provisioning profile in ios/profiles/; the signed app will install "
            "only\n      on a device already registered to this identity"
        )

    echo(f"[ios] signing as {identity}")
    run(
        [
            "xcrun", "codesign", "--force", "--timestamp=none",
            "--entitlements", str(generated / "entitlements.plist"),
            "--sign", identity, str(bundle),
        ]
    )


def _ipa(target: Target, bundle: Path) -> Path:
    """An .ipa is a zip with the bundle under Payload/."""
    archive = target.out / f"{target.app.product}-{target.app.version}.ipa"
    archive.unlink(missing_ok=True)
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as package:
        for item in sorted(bundle.rglob("*")):
            if item.is_file():
                package.write(item, Path("Payload") / bundle.name / item.relative_to(bundle))
    report(target, archive)
    return archive


def dev(target: Target) -> Path:
    if target.fmt == "ipa":
        raise die("dev runs on the simulator; drop --format ipa")
    bundle = build(target)

    booted = [
        line for line in capture(["xcrun", "simctl", "list", "devices", "booted"]).splitlines()
        if "(Booted)" in line
    ]
    if not booted:
        raise die(
            "no simulator is running.\n"
            "       Start one:  open -a Simulator\n"
            "       Or list them:  xcrun simctl list devices available"
        )

    device = target.device or "booted"
    echo(f"[ios] installing to {booted[0].strip() if device == 'booted' else device}")
    run(["xcrun", "simctl", "install", device, str(bundle)])
    run(["xcrun", "simctl", "launch", device, target.app.bundle_id])
    return bundle


def clean(target: Target) -> None:
    for folder in (target.generated, target.out):
        if folder.exists():
            shutil.rmtree(folder, ignore_errors=True)
            echo(f"removed {folder}")


def doctor() -> list[tuple[bool, str, str]]:
    rows: list[tuple[bool, str, str]] = []

    xcrun = bool(capture(["xcrun", "--version"]))
    rows.append((xcrun, "xcrun", "present" if xcrun else XCODE_HINT))
    if not xcrun:
        return rows

    for sdk, label in (("iphonesimulator", "simulator SDK"), ("iphoneos", "device SDK")):
        path = capture(["xcrun", "--sdk", sdk, "--show-sdk-path"])
        rows.append((bool(path), label, path or XCODE_HINT))

    actool = bool(capture(["xcrun", "--find", "actool"]))
    rows.append((actool, "actool", "present" if actool else "icons will be skipped"))

    available = [
        line.strip()
        for line in capture(["xcrun", "simctl", "list", "devices", "available"]).splitlines()
        if "iPhone" in line
    ]
    booted = [line for line in available if "(Booted)" in line]
    rows.append(
        (
            bool(available),
            "simulators",
            f"{len(available)} available, {len(booted)} booted"
            if available
            else "install a runtime in Xcode > Settings > Platforms",
        )
    )

    identities = [
        line.strip()
        for line in capture(["security", "find-identity", "-v", "-p", "codesigning"]).splitlines()
        if "Apple Development" in line or "iPhone" in line
    ]
    rows.append(
        (
            True,
            "signing identity",
            identities[0] if identities else "none — simulator builds only",
        )
    )
    return rows
