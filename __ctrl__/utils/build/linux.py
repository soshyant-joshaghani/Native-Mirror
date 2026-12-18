"""The Linux client: one C file, compiled by cc against GTK 3 and WebKitGTK.

No build system: pkg-config says where the headers and libraries are, and the compiler is
called once. Untested — see platforms.json.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

from lib import icons
from lib.render import c_string, render_file
from lib.shell import die, echo, run, which
from lib.toolchain import linux_install_hint, linux_webkit_package, pkg_config, pkg_config_exists
from utils.build.common import Target, base_values, devtools_on, rendered, report, user_agent

GTK_PACKAGE = "gtk+-3.0"


def _host_array(hosts: list[str]) -> str:
    """A C array initialiser, never empty: a zero-length array will not compile."""
    items = hosts or [""]
    return "{ " + ", ".join(f'"{c_string(host)}"' for host in items) + " }"


def _compiler() -> str:
    for name in ("cc", "gcc", "clang"):
        if which(name):
            return name
    raise die(f"no C compiler found (cc, gcc, clang).\n       {linux_install_hint()}")


def _packages() -> list[str]:
    webkit = linux_webkit_package()
    if webkit is None:
        raise die(
            "WebKitGTK development files not found (webkit2gtk-4.1 or 4.0).\n"
            f"       {linux_install_hint()}"
        )
    if not pkg_config_exists(GTK_PACKAGE):
        raise die(f"GTK 3 development files not found.\n       {linux_install_hint()}")
    return [GTK_PACKAGE, webkit]


def _values(target: Target) -> dict[str, object]:
    app = target.app
    values = base_values(target)
    values.update(
        {
            "app_name_c": c_string(app.name),
            "url_c": c_string(app.url),
            "internal_hosts_c": _host_array(app.internal_hosts),
            "external_hosts_c": _host_array(app.external_hosts),
            "devtools": 1 if devtools_on(target) else 0,
            # WebKitGTK can show page notifications through GNotification, so it always can.
            "notifications": 1,
            "has_user_agent": 1 if user_agent(target) else 0,
            "user_agent_suffix": c_string(user_agent(target)),
        }
    )
    return values


def _prepare(target: Target) -> Path:
    # Linux builds carry no extensions; this refuses a store build that asks for some it holds.
    target.active_extensions()
    generated = target.fresh_generated()
    values = _values(target)
    render_file(target.source / "mirror_config.h.tmpl", generated / "mirror_config.h", values)
    render_file(
        target.source / "mirror.desktop.tmpl",
        generated / f"{target.app.id}.desktop",
        values,
    )
    icons.copy_tree(
        icons.ensure(
            "linux", target.app.icon, background=target.app.icon_background, app_id=target.app.id
        ),
        generated / "icons",
    )
    return generated


def build(target: Target) -> Path:
    target.check()
    target.banner()

    generated = _prepare(target)
    if target.render_only:
        rendered(target)
        return generated

    packages = _packages()
    echo(f"[linux] {', '.join(packages)}")

    out = target.fresh_out()
    binary = out / target.app.id

    flags = ["-std=c11", "-Wall", "-Wextra", f"-I{generated}"]
    flags += ["-g", "-O0"] if target.dev else ["-O2", "-DNDEBUG"]

    run(
        [
            _compiler(),
            *flags,
            *pkg_config(packages, "--cflags"),
            str(target.source / "mirror.c"),
            "-o",
            str(binary),
            *pkg_config(packages, "--libs"),
        ],
        cwd=target.source,
    )
    if not binary.is_file():
        raise die("the compiler reported success but produced no binary")
    binary.chmod(0o755)

    # The .desktop file and the icons go beside the binary so the whole thing installs by
    # copy; nothing here touches the system.
    shutil.copy2(generated / f"{target.app.id}.desktop", out / f"{target.app.id}.desktop")
    if (out / "icons").exists():
        shutil.rmtree(out / "icons", ignore_errors=True)
    shutil.copytree(generated / "icons", out / "icons")

    report(target, binary)
    echo("  to install for this user:")
    echo(f"    install -Dm755 {binary} ~/.local/bin/{target.app.id}")
    echo(f"    install -Dm644 {out / f'{target.app.id}.desktop'} ~/.local/share/applications/{target.app.id}.desktop")
    echo(f"    cp -r {out / 'icons' / 'hicolor'} ~/.local/share/icons/")
    echo("    update-desktop-database ~/.local/share/applications")
    echo("")
    return binary


def dev(target: Target) -> Path:
    binary = build(target)
    echo(f"[linux] launching {binary.name}")
    subprocess.Popen([str(binary)], cwd=str(binary.parent), start_new_session=True)
    return binary


def clean(target: Target) -> None:
    for folder in (target.generated, target.out):
        if folder.exists():
            shutil.rmtree(folder, ignore_errors=True)
            echo(f"removed {folder}")


def doctor() -> list[tuple[bool, str, str]]:
    rows: list[tuple[bool, str, str]] = []
    hint = linux_install_hint()

    compiler = next((name for name in ("cc", "gcc", "clang") if which(name)), None)
    rows.append((compiler is not None, "C compiler", str(which(compiler)) if compiler else hint))

    has_pkg_config = which("pkg-config") is not None
    rows.append(
        (has_pkg_config, "pkg-config", str(which("pkg-config")) if has_pkg_config else hint)
    )

    if has_pkg_config:
        rows.append(
            (
                pkg_config_exists(GTK_PACKAGE),
                "GTK 3 headers",
                GTK_PACKAGE if pkg_config_exists(GTK_PACKAGE) else hint,
            )
        )
        webkit = linux_webkit_package()
        rows.append((webkit is not None, "WebKitGTK headers", webkit or hint))

    return rows
