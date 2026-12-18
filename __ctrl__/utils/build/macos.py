"""The macOS client: clang over one .m file, assembled into a .app by hand.

No Xcode project and no xcodebuild: a .app is a directory with a known shape, and clang
plus iconutil are enough to make one. Untested — see platforms.json.
"""

from __future__ import annotations

import shutil
from pathlib import Path

from lib import icons
from lib.render import c_string, render_file, xml_text
from lib.shell import capture, die, echo, run, which
from lib.toolchain import clang_path, host_arch, macos_sdk_path, xcode_select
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

XCODE_HINT = "Install the command line tools:  xcode-select --install"


def _host_array(hosts: list[str]) -> str:
    items = hosts or [""]
    return "{ " + ", ".join(f'"{c_string(host)}"' for host in items) + " }"


def _values(target: Target) -> dict[str, object]:
    app = target.app
    values = base_values(target)
    values.update(
        {
            "app_name_c": c_string(app.name),
            "app_name_xml": xml_text(app.name),
            "url_c": c_string(app.url),
            "internal_hosts_c": _host_array(app.internal_hosts),
            "external_hosts_c": _host_array(app.external_hosts),
            "remember_window": 1 if app.window.get("remember", True) else 0,
            "devtools": 1 if devtools_on(target) else 0,
            "zoom": 1 if app.zoom else 0,
            "has_user_agent": 1 if user_agent(target) else 0,
            "user_agent_suffix": c_string(user_agent(target)),
            "extension_config_c": c_string(extension_config(target)),
        }
    )
    return values


def _prepare(target: Target) -> Path:
    generated = target.fresh_generated()
    values = _values(target)
    render_file(target.source / "mirror_config.h.tmpl", generated / "mirror_config.h", values)
    render_file(target.source / "Info.plist.tmpl", generated / "Info.plist", values)
    apple_sources(target, generated)
    icons.copy_tree(
        icons.ensure(
            "macos", target.app.icon, background=target.app.icon_background, app_id=target.app.id
        ),
        generated,
    )
    return generated


def _icns(generated: Path) -> Path | None:
    """iconutil turns the .iconset directory into the single .icns a bundle wants."""
    iconset = generated / "AppIcon.iconset"
    icns = generated / "AppIcon.icns"
    if which("iconutil") is None:
        echo("[macos] iconutil not found; the app will use the generic icon")
        return None
    run(["iconutil", "-c", "icns", str(iconset), "-o", str(icns)])
    return icns if icns.is_file() else None


def build(target: Target) -> Path:
    target.check()
    target.banner()

    generated = _prepare(target)
    if target.render_only:
        rendered(target)
        return generated

    if xcode_select() is None or clang_path() is None:
        raise die(f"clang / the macOS SDK not found.\n       {XCODE_HINT}")

    out = target.fresh_out()
    bundle = out / f"{target.app.product}.app"
    if bundle.exists():
        shutil.rmtree(bundle)
    binaries = bundle / "Contents" / "MacOS"
    resources = bundle / "Contents" / "Resources"
    binaries.mkdir(parents=True, exist_ok=True)
    resources.mkdir(parents=True, exist_ok=True)

    executable = binaries / target.app.product
    sources, frameworks = apple_sources(target, generated)
    flags = [
        "-ObjC",
        "-fobjc-arc",
        "-fmodules",
        "-mmacosx-version-min=11.0",
        f"-I{generated}",
        f"-I{APPLE_SHARED}",
        "-framework",
        "Cocoa",
        "-framework",
        "WebKit",
        *(part for name in frameworks for part in ("-framework", name)),
    ]
    flags += ["-g", "-O0"] if target.dev else ["-O2", "-DNDEBUG"]
    # Universal where the SDK allows it, so one .app runs on Apple silicon and Intel.
    flags += ["-arch", "arm64", "-arch", "x86_64"] if not target.dev else ["-arch", host_arch()]

    run(
        ["clang", *flags, str(target.source / "mirror.m"), *(str(path) for path in sources), "-o", str(executable)],
        cwd=target.source,
    )
    if not executable.is_file():
        raise die("clang reported success but produced no executable")
    executable.chmod(0o755)

    shutil.copy2(generated / "Info.plist", bundle / "Contents" / "Info.plist")
    (bundle / "Contents" / "PkgInfo").write_text("APPL????", encoding="ascii")
    icns = _icns(generated)
    if icns is not None:
        shutil.copy2(icns, resources / "AppIcon.icns")

    if target.codesign:
        echo(f"[macos] signing as {target.codesign}")
        run(
            [
                "codesign", "--force", "--deep", "--options", "runtime",
                "--sign", target.codesign, str(bundle),
            ]
        )
    else:
        # An unsigned bundle still runs locally, but Gatekeeper stops it elsewhere.
        echo("[macos] not signed: it runs here, but another Mac will refuse it")
        echo('           sign with:  --codesign "Developer ID Application: …"')

    if target.fmt == "dmg":
        return _dmg(target, bundle)

    report(target, bundle)
    return bundle


def _dmg(target: Target, bundle: Path) -> Path:
    image = target.out / f"{target.app.product}-{target.app.version}.dmg"
    image.unlink(missing_ok=True)
    staging = target.generated / "dmg"
    if staging.exists():
        shutil.rmtree(staging)
    staging.mkdir(parents=True)
    shutil.copytree(bundle, staging / bundle.name)
    run(
        [
            "hdiutil", "create", "-volname", target.app.name,
            "-srcfolder", str(staging), "-ov", "-format", "UDZO", str(image),
        ]
    )
    report(target, image)
    return image


def dev(target: Target) -> Path:
    bundle = build(target)
    echo(f"[macos] launching {bundle.name}")
    run(["open", str(bundle)])
    return bundle


def clean(target: Target) -> None:
    for folder in (target.generated, target.out):
        if folder.exists():
            shutil.rmtree(folder, ignore_errors=True)
            echo(f"removed {folder}")


def doctor() -> list[tuple[bool, str, str]]:
    rows: list[tuple[bool, str, str]] = []
    developer = xcode_select()
    rows.append((developer is not None, "Xcode tools", str(developer) if developer else XCODE_HINT))

    clang = clang_path()
    rows.append((clang is not None, "clang", str(clang) if clang else XCODE_HINT))

    sdk = macos_sdk_path()
    rows.append((sdk is not None, "macOS SDK", sdk or XCODE_HINT))

    rows.append(
        (
            which("iconutil") is not None,
            "iconutil",
            "present" if which("iconutil") else "icons will fall back to the generic one",
        )
    )

    identities = capture(["security", "find-identity", "-v", "-p", "codesigning"])
    signing = [line.strip() for line in identities.splitlines() if "Developer ID" in line]
    rows.append(
        (
            True,
            "signing identity",
            signing[0] if signing else "none — unsigned builds run locally only",
        )
    )
    return rows
