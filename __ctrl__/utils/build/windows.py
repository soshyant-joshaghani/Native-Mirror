"""The Windows client: cl.exe over a few .cpp files, linked against the static WebView2 loader.

No MSBuild, no .vcxproj, no NuGet client. ctrl loads the MSVC environment itself, unzips
the WebView2 SDK into __ctrl__/.cache, renders the config header, and compiles: the window
(mirror.cpp), the channel (mirror_channel.cpp, mirror_json.cpp), and for a store whose entry
says so, the copy's extensions/windows/.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

from lib import icons
from lib.env import env_value
from lib.paths import CACHE
from lib.render import c_string, render_file, xml_text
from lib.shell import die, echo, run
from lib.toolchain import msvc_env, webview2_paths, webview2_runtime_version, windows_sdk_tool
from utils.build.common import (
    Target,
    base_values,
    devtools_on,
    extension_config,
    rendered,
    report,
    user_agent,
)

# The shell's own sources, beside mirror.cpp.
SOURCES = ("mirror.cpp", "mirror_channel.cpp", "mirror_json.cpp")


def _host_array(hosts: list[str]) -> str:
    """A C array initialiser. Never empty: a zero-length array will not compile, and the
    matcher already treats an empty pattern as no match."""
    items = hosts or [""]
    return "{ " + ", ".join(f'L"{c_string(host)}"' for host in items) + " }"


def _version_commas(version: str) -> str:
    parts = [part for part in version.replace("-", ".").split(".") if part.isdigit()]
    parts = (parts + ["0", "0", "0", "0"])[:4]
    return ",".join(parts)


def _values(target: Target) -> dict[str, object]:
    app = target.app
    values = base_values(target)
    values.update(
        {
            "app_name_w": c_string(app.name),
            "url_w": c_string(app.url),
            "internal_hosts_c": _host_array(app.internal_hosts),
            "external_hosts_c": _host_array(app.external_hosts),
            "remember_window": 1 if app.window.get("remember", True) else 0,
            "devtools": 1 if devtools_on(target) else 0,
            "context_menu": 1 if app.context_menu else 0,
            "zoom": 1 if app.zoom else 0,
            # Page notifications reach the tray. Always on: a mirror with no notifications
            # at all is a worse app, and the cost is one tray icon created on first use.
            "notifications": 1,
            "has_user_agent": 1 if user_agent(target) else 0,
            "user_agent_suffix": c_string(user_agent(target)),
            "version_commas": _version_commas(app.version),
            "extension_config_c": c_string(extension_config(target)),
        }
    )
    return values


def _extensions(target: Target, generated: Path) -> tuple[list[Path], list[str]]:
    """Write mirror_extensions.cpp, which registers what this build carries; return the sources and libs."""
    active = target.active_extensions()
    declarations = "".join(f"void {item.manifest['register']}();\n" for item in active)
    calls = "".join(f"    {item.manifest['register']}();\n" for item in active)
    registry = generated / "mirror_extensions.cpp"
    registry.write_text(
        "// Written by native-mirror-ctrl for this build. Do not edit: it is overwritten and git-ignored.\n"
        "// The extensions this build carries, from extensions/windows/ of this copy.\n\n"
        f"{declarations}\nvoid MirrorRegisterExtensions() {{\n{calls}}}\n",
        encoding="utf-8",
    )
    sources = [registry]
    libs: list[str] = []
    for item in active:
        sources += item.sources()
        libs += [lib for lib in item.manifest.get("libs", []) if lib not in libs]
    if active:
        echo(f"[windows] extensions: {', '.join(f'{item.name} {item.version}'.strip() for item in active)}")
    return sources, libs


def _rc_path(path: Path) -> str:
    return str(path).replace("\\", "\\\\")


def _compile_resources(target: Target, env: dict[str, str], generated: Path) -> Path:
    """rc.exe turns the icon, manifest and version block into one .res the linker swallows."""
    rc_file = generated / "mirror.rc"
    res_file = generated / "mirror.res"
    run(
        ["rc.exe", "/nologo", "/fo", str(res_file), str(rc_file)],
        cwd=target.source,
        env=env,
    )
    if not res_file.is_file():
        raise die("rc.exe produced no .res")
    return res_file


# What Partner Center calls the package's identity, and the env keys that carry it.
MSIX_IDENTITY = {
    "identity_name": "MSIX_IDENTITY_NAME",
    "publisher": "MSIX_PUBLISHER",
    "publisher_name": "MSIX_PUBLISHER_NAME",
}


def _msix_identity() -> dict[str, str]:
    values = {field: env_value(key) or "" for field, key in MSIX_IDENTITY.items()}
    missing = [MSIX_IDENTITY[field] for field, value in values.items() if not value]
    if missing:
        raise die(
            f"a Store package needs its identity: set {', '.join(missing)} in __ctrl__/.env.\n"
            "       Partner Center shows the three under the app's Product identity."
        )
    return values


def _msix_version(version: str) -> str:
    """The Store wants four numbers and keeps the last one for itself."""
    parts = [part for part in version.replace("-", ".").split(".") if part.isdigit()]
    return ".".join((parts + ["0", "0", "0"])[:3]) + ".0"


def _package_msix(target: Target, exe: Path, generated: Path, identity: dict[str, str]) -> Path:
    app = target.app
    folder = generated / "msix"
    folder.mkdir(parents=True, exist_ok=True)
    shutil.copy2(exe, folder / exe.name)
    icons.msix_logos(app.icon, folder / "Assets")
    values = {
        **identity,
        "app_name": app.name,
        "executable": exe.name,
        "scheme": app.scheme,
        "tile_color": app.icon_background,
        "msix_version": _msix_version(app.version),
    }
    render_file(
        target.source / "AppxManifest.xml.tmpl",
        folder / "AppxManifest.xml",
        {key: xml_text(value) for key, value in values.items()},
    )
    package = target.out / f"{app.product}.msix"
    makeappx = windows_sdk_tool("makeappx.exe")
    if makeappx is None:
        raise die("makeappx.exe not found: install the Windows SDK (Visual Studio Installer, Windows 11 SDK)")
    run([str(makeappx), "pack", "/o", "/d", str(folder), "/p", str(package)], cwd=target.source)
    if not package.is_file():
        raise die("makeappx reported success but produced no .msix")
    return package


def build(target: Target) -> Path:
    target.check()
    target.banner()
    # Before anything is compiled: a package without its identity cannot be made.
    identity = _msix_identity() if target.fmt == "msix" and not target.render_only else {}

    # --render touches no toolchain and no network, so the SDK lookups wait until after it.
    runtime = None if target.render_only else webview2_runtime_version()
    if target.render_only:
        pass
    elif runtime:
        echo(f"[windows] WebView2 runtime {runtime}")
    else:
        echo(
            "[windows] warning: no WebView2 runtime found on this machine. The app will "
            "build,\n           but it needs the runtime to start. Windows 11 has it; "
            "otherwise:\n           winget install -e --id Microsoft.EdgeWebView2Runtime"
        )

    generated = target.fresh_generated()
    values = _values(target)

    # The icon the window, taskbar and alt-tab card use, derived from static/icon.png.
    icon_dir = icons.ensure(
        "windows", target.app.icon, background=target.app.icon_background, app_id=target.app.id
    )
    values["icon_rc_path"] = _rc_path(icon_dir / "app.ico")
    values["manifest_rc_path"] = _rc_path(target.source / "mirror.manifest")
    values["file_flags"] = (
        "VS_FF_DEBUG | VS_FF_PRERELEASE" if target.dev else "0x0L"
    )

    render_file(target.source / "mirror_config.h.tmpl", generated / "mirror_config.h", values)
    render_file(target.source / "mirror.rc.tmpl", generated / "mirror.rc", values)
    extension_sources, extension_libs = _extensions(target, generated)
    if target.render_only:
        rendered(target)
        return generated

    env = msvc_env("x64")
    include, loader = webview2_paths("x64")
    resources = _compile_resources(target, env, generated)

    out = target.fresh_out()
    exe = out / f"{target.app.product}.exe"
    objects = generated / "obj"
    objects.mkdir(parents=True, exist_ok=True)

    compile_flags = [
        "/nologo",
        "/std:c++17",
        "/EHsc",
        "/utf-8",          # the app name and URL may be non-ASCII
        "/W3",
        "/DUNICODE",
        "/D_UNICODE",
        f"/I{include}",
        f"/I{generated}",
        f"/I{target.source}",   # mirror_extension.h, for the extensions
    ]
    if target.dev:
        # /MTd so the binary still stands alone, /Zi so a crash has a stack.
        compile_flags += ["/Od", "/Zi", "/MTd", "/DDEBUG"]
    else:
        # /MT: the static CRT, so the .exe needs no VC redistributable beside it.
        compile_flags += ["/O1", "/Gy", "/GF", "/MT", "/DNDEBUG"]

    link_flags = [
        "/link",
        "/SUBSYSTEM:WINDOWS",
        "/MANIFEST:NO",    # the manifest is already in the .res
        str(loader),
        "user32.lib",
        "gdi32.lib",
        "ole32.lib",
        "oleaut32.lib",
        "advapi32.lib",
        "shell32.lib",
        "shlwapi.lib",
        "dwmapi.lib",
        "version.lib",
        *extension_libs,
    ]
    link_flags += ["/DEBUG"] if target.dev else ["/OPT:REF", "/OPT:ICF", "/INCREMENTAL:NO"]

    run(
        [
            "cl.exe",
            *compile_flags,
            f"/Fo{objects}\\",
            f"/Fd{objects}\\",
            f"/Fe{exe}",
            *(str(target.source / name) for name in SOURCES),
            *(str(path) for path in extension_sources),
            str(resources),
            *link_flags,
        ],
        cwd=target.source,
        env=env,
    )

    if not exe.is_file():
        raise die("the compiler reported success but produced no .exe")
    for stray in out.glob("*.exp"):
        stray.unlink(missing_ok=True)
    if target.fmt == "msix":
        package = _package_msix(target, exe, generated, identity)
        report(target, package)
        return package
    report(target, exe)
    return exe


def dev(target: Target) -> Path:
    exe = build(target)
    echo(f"[windows] launching {exe.name}")
    # Detached: ctrl's own window should come back to the prompt, not babysit the app.
    subprocess.Popen(
        [str(exe)],
        cwd=str(exe.parent),
        creationflags=getattr(subprocess, "DETACHED_PROCESS", 0),
    )
    return exe


def clean(target: Target) -> None:
    for folder in (target.generated, target.out):
        if folder.exists():
            shutil.rmtree(folder, ignore_errors=True)
            echo(f"removed {folder}")


def doctor() -> list[tuple[bool, str, str]]:
    """[(ok, what, detail)] for the doctor command."""
    from lib.toolchain import MSVC_HINT, msvc_root, vcvars_bat

    rows: list[tuple[bool, str, str]] = []
    root = msvc_root()
    rows.append(
        (root is not None, "MSVC build tools", str(root) if root else MSVC_HINT)
    )
    script = vcvars_bat("x64")
    if root is not None:
        rows.append((script is not None, "vcvars64.bat", str(script) if script else "not found"))
        if script is not None:
            try:
                env = msvc_env("x64")
                cl = shutil.which("cl.exe", path=env.get("PATH", ""))
                rows.append((cl is not None, "cl.exe", cl or "not on the vcvars PATH"))
                rc = shutil.which("rc.exe", path=env.get("PATH", ""))
                rows.append(
                    (
                        rc is not None,
                        "rc.exe (Windows SDK)",
                        rc or "install a Windows 10/11 SDK in the VS installer",
                    )
                )
            except SystemExit as exc:
                rows.append((False, "vcvars environment", str(exc)))

    runtime = webview2_runtime_version()
    rows.append(
        (
            runtime is not None,
            "WebView2 runtime",
            runtime
            or "winget install -e --id Microsoft.EdgeWebView2Runtime  (built into Windows 11)",
        )
    )

    sdk = CACHE / "webview2"
    have_sdk = any(sdk.glob("*/build/native/include/WebView2.h"))
    rows.append(
        (
            True,
            "WebView2 SDK",
            "cached" if have_sdk else "will be downloaded on first build (~2 MB)",
        )
    )
    return rows
