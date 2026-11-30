"""Printing, process running, and host detection. Every other module goes through this."""

from __future__ import annotations

import os
import platform as host_platform
import shutil
import subprocess
import sys
from pathlib import Path

CTRL_NAME = "native-mirror-ctrl"


def echo(message: str = "") -> None:
    print(message, flush=True)


def warn(message: str) -> None:
    echo(f"warning: {message}")


def die(message: str) -> SystemExit:
    """Raise this: `raise die(...)`. Keeps the call site readable about control flow."""
    return SystemExit(f"error: {message}")


def host_os() -> str:
    system = host_platform.system().lower()
    if system.startswith("win"):
        return "windows"
    if system == "darwin":
        return "macos"
    return "linux"


def caller_cwd() -> Path:
    """Where the user typed the command, so a relative --icon path means what they meant."""
    return Path(os.environ.get("NATIVE_MIRROR_CALLER_CWD", os.getcwd()))


def quote(cmd: list[str]) -> str:
    return " ".join(f'"{part}"' if " " in part else part for part in cmd)


def _argv(cmd: list[str], env: dict[str, str] | None = None) -> list[str]:
    """Windows: *.cmd / *.bat shims (gradlew.bat, adb wrappers) need cmd /c.

    Resolution uses the PATH we are about to run with, not this process's — cl.exe and
    rc.exe only exist on the PATH that vcvars built.
    """
    search = (env or os.environ).get("PATH")
    exe = shutil.which(cmd[0], path=search)
    if exe is None:
        if Path(cmd[0]).is_file():
            exe = cmd[0]
        else:
            raise die(f"{cmd[0]!r} not found on PATH. Run: {CTRL_NAME} doctor")
    if sys.platform == "win32" and str(exe).lower().endswith((".cmd", ".bat")):
        return ["cmd", "/c", str(exe), *cmd[1:]]
    return [str(exe), *cmd[1:]]


def run(
    cmd: list[str],
    *,
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
    check: bool = True,
    quiet: bool = False,
) -> int:
    if not quiet:
        echo(f"$ {quote(cmd)}")
    code = subprocess.run(
        _argv(cmd, env),
        cwd=None if cwd is None else str(cwd),
        env=env,
        check=False,  # the caller's `check` flag decides, below
    ).returncode
    if check and code != 0:
        raise SystemExit(code)
    return code


def capture(cmd: list[str], *, cwd: Path | None = None, env: dict[str, str] | None = None) -> str:
    """stdout of a command that is only being asked a question. Empty string on failure."""
    try:
        done = subprocess.run(
            _argv(cmd, env),
            cwd=None if cwd is None else str(cwd),
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
    except (OSError, SystemExit):
        return ""
    return done.stdout.strip() if done.returncode == 0 else ""


def which(name: str) -> Path | None:
    found = shutil.which(name)
    return Path(found) if found else None
