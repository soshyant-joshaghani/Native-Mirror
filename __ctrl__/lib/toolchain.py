"""Finding the compilers and SDKs each client needs, and saying plainly what is missing.

Nothing here installs anything. Every lookup returns None or raises with the fix, so
`doctor` can report and `build` can stop early instead of failing inside a compiler.
"""

from __future__ import annotations

import json
import os
import platform as host_platform
import re
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

from lib.paths import CACHE
from lib.shell import capture, die, echo, host_os, which

# --- Windows: MSVC -----------------------------------------------------------------------------

VSWHERE = (
    Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"))
    / "Microsoft Visual Studio"
    / "Installer"
    / "vswhere.exe"
)

MSVC_HINT = (
    "Install the C++ build tools:\n"
    "         winget install -e --id Microsoft.VisualStudio.2022.BuildTools "
    '--override "--quiet --add Microsoft.VisualStudio.Workload.VCTools --includeRecommended"\n'
    "       or tick 'Desktop development with C++' in the Visual Studio Installer."
)


def msvc_root() -> Path | None:
    """The Visual Studio install that actually carries cl.exe."""
    if not VSWHERE.is_file():
        return None
    out = capture(
        [
            str(VSWHERE),
            "-latest",
            "-products",
            "*",
            "-requires",
            "Microsoft.VisualStudio.Component.VC.Tools.x86.x64",
            "-property",
            "installationPath",
        ]
    )
    first = out.splitlines()[0].strip() if out else ""
    return Path(first) if first and Path(first).is_dir() else None


def vcvars_bat(arch: str = "x64") -> Path | None:
    root = msvc_root()
    if root is None:
        return None
    script = root / "VC" / "Auxiliary" / "Build" / f"vcvars{'64' if arch == 'x64' else arch}.bat"
    return script if script.is_file() else None


_MSVC_ENV_CACHE: dict[str, dict[str, str]] = {}


def msvc_env(arch: str = "x64") -> dict[str, str]:
    """The environment a developer prompt would have: cl.exe, link.exe, rc.exe, INCLUDE, LIB."""
    if arch in _MSVC_ENV_CACHE:
        return dict(_MSVC_ENV_CACHE[arch])
    script = vcvars_bat(arch)
    if script is None:
        raise die(f"MSVC build tools not found (cl.exe).\n       {MSVC_HINT}")

    # vcvars only exports into its own cmd session, so ask that session to print `set`.
    # shell=True and a plain string: passing a list makes Python escape the quotes around
    # the path, and cmd then cannot find the batch file. `call` first, so cmd does not
    # strip the outer quotes of a string that starts with one.
    done = subprocess.run(
        f'call "{script}" >nul 2>&1 && set',
        shell=True,
        capture_output=True,
        text=True,
        check=False,
    )
    if done.returncode != 0:
        raise die(f"{script.name} failed:\n{done.stderr.strip() or done.stdout.strip()}")

    env = dict(os.environ)
    for line in done.stdout.splitlines():
        if "=" in line:
            key, _, value = line.partition("=")
            env[key] = value
    if not shutil.which("cl.exe", path=env.get("PATH", "")):
        raise die(f"{script.name} ran but cl.exe is still not on PATH.\n       {MSVC_HINT}")
    _MSVC_ENV_CACHE[arch] = env
    return dict(env)


# --- Windows: the WebView2 SDK ------------------------------------------------------------------
#
# The SDK is a NuGet package, and a NuGet package is a zip. Fetching and unzipping it keeps
# the only Windows prerequisite "MSVC", with no NuGet client and no MSBuild in the picture.

WEBVIEW2_PACKAGE = "microsoft.web.webview2"
WEBVIEW2_PINNED = "1.0.2903.40"
WEBVIEW2_INDEX = f"https://api.nuget.org/v3-flatcontainer/{WEBVIEW2_PACKAGE}/index.json"


def _version_key(value: str) -> tuple[int, ...]:
    return tuple(int(part) for part in re.findall(r"\d+", value)[:4])


def webview2_latest_version() -> str:
    try:
        with urllib.request.urlopen(WEBVIEW2_INDEX, timeout=20) as response:
            versions = json.loads(response.read().decode("utf-8"))["versions"]
        stable = [v for v in versions if "-" not in v]
        return max(stable, key=_version_key) if stable else WEBVIEW2_PINNED
    except (urllib.error.URLError, OSError, ValueError, KeyError):
        return WEBVIEW2_PINNED


def webview2_sdk(*, version: str | None = None, quiet: bool = False) -> Path:
    """The extracted SDK, downloading it on first use. Returns the package root."""
    root = CACHE / "webview2"
    if version is None:
        existing = sorted(
            (p for p in root.glob("*/build/native/include/WebView2.h")),
            key=lambda p: _version_key(p.parents[3].name),
        )
        if existing:
            return existing[-1].parents[3]
        version = os.environ.get("NATIVE_MIRROR_WEBVIEW2_VERSION") or webview2_latest_version()

    target = root / version
    if (target / "build" / "native" / "include" / "WebView2.h").is_file():
        return target

    url = f"https://api.nuget.org/v3-flatcontainer/{WEBVIEW2_PACKAGE}/{version}/{WEBVIEW2_PACKAGE}.{version}.nupkg"
    if not quiet:
        echo(f"[webview2] fetching SDK {version}")
    target.mkdir(parents=True, exist_ok=True)
    archive = target / "sdk.nupkg"
    try:
        with urllib.request.urlopen(url, timeout=120) as response, archive.open("wb") as out:
            shutil.copyfileobj(response, out)
    except (urllib.error.URLError, OSError) as exc:
        shutil.rmtree(target, ignore_errors=True)
        raise die(
            f"could not download the WebView2 SDK ({exc}).\n"
            f"       Fetch it by hand from {url}\n"
            f"       and unzip it into {target}"
        ) from None

    with zipfile.ZipFile(archive) as bundle:
        for entry in bundle.namelist():
            if entry.startswith("build/native/") and not entry.endswith("/"):
                bundle.extract(entry, target)
    archive.unlink(missing_ok=True)

    header = target / "build" / "native" / "include" / "WebView2.h"
    if not header.is_file():
        raise die(f"the WebView2 package unpacked without WebView2.h: {target}")
    if not quiet:
        echo(f"[webview2] ready: {target}")
    return target


def windows_sdk_tool(name: str) -> Path | None:
    """A tool out of the newest installed Windows SDK that has it (x64)."""
    root = Path(os.environ.get("ProgramFiles(x86)") or r"C:\Program Files (x86)") / "Windows Kits" / "10" / "bin"
    if not root.is_dir():
        return None
    versions = [item for item in root.iterdir() if item.name.startswith("10.")]
    for version in sorted(versions, key=lambda item: _version_key(item.name), reverse=True):
        candidate = version / "x64" / name
        if candidate.is_file():
            return candidate
    return None


def webview2_paths(arch: str = "x64") -> tuple[Path, Path]:
    """(include dir, static loader .lib) for the compiler."""
    sdk = webview2_sdk()
    include = sdk / "build" / "native" / "include"
    lib = sdk / "build" / "native" / arch / "WebView2LoaderStatic.lib"
    if not lib.is_file():
        raise die(f"WebView2LoaderStatic.lib missing for {arch}: {lib}")
    return include, lib


def webview2_runtime_version() -> str | None:
    """The Edge WebView2 runtime installed on this machine, if any."""
    if host_os() != "windows":
        return None
    try:
        import winreg
    except ImportError:
        return None
    key_path = r"SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
    for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        for path in (key_path, key_path.replace(r"WOW6432Node\\", "")):
            try:
                with winreg.OpenKey(hive, path) as key:
                    value, _ = winreg.QueryValueEx(key, "pv")
                    if value and value != "0.0.0.0":
                        return str(value)
            except OSError:
                continue
    return None


# --- Android -----------------------------------------------------------------------------------

ANDROID_HINT = (
    "Install the Android SDK (Android Studio, or the command line tools) and set\n"
    "       ANDROID_HOME, or let it sit at the default ~/Android/Sdk."
)


def android_sdk() -> Path | None:
    for var in ("ANDROID_HOME", "ANDROID_SDK_ROOT"):
        value = os.environ.get(var)
        if value and Path(value).is_dir():
            return Path(value)
    candidates: list[Path] = []
    if sys.platform == "win32" and os.environ.get("LOCALAPPDATA"):
        candidates.append(Path(os.environ["LOCALAPPDATA"]) / "Android" / "Sdk")
    candidates += [
        Path.home() / "Android" / "Sdk",
        Path.home() / "Library" / "Android" / "sdk",
        Path.home() / "Android" / "sdk",
    ]
    return next((item for item in candidates if item.is_dir()), None)


def android_jdk(sdk: Path | None = None) -> Path | None:
    """A JDK 17+: JAVA_HOME, then the slim ~/Android/jdk-17 layout, then Studio's bundled JBR."""
    candidates: list[Path] = []
    value = os.environ.get("JAVA_HOME")
    if value:
        candidates.append(Path(value))
    if sdk is not None:
        candidates.append(sdk.parent / "jdk-17")
    candidates += [
        Path.home() / "Android" / "jdk-17",
        Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
        / "Android"
        / "Android Studio"
        / "jbr",
        Path("/Applications/Android Studio.app/Contents/jbr/Contents/Home"),
        Path("/opt/android-studio/jbr"),
    ]
    for path in candidates:
        if path.is_dir() and (path / "bin").is_dir():
            return path
    found = which("javac")
    return found.parent.parent if found else None


def java_version(jdk: Path) -> int | None:
    exe = jdk / "bin" / ("java.exe" if sys.platform == "win32" else "java")
    if not exe.is_file():
        return None
    done = subprocess.run([str(exe), "-version"], capture_output=True, text=True, check=False)
    text = (done.stderr or "") + (done.stdout or "")
    match = re.search(r'version "(\d+)', text)
    return int(match.group(1)) if match else None


def adb_path() -> Path | None:
    sdk = android_sdk()
    if sdk:
        exe = sdk / "platform-tools" / ("adb.exe" if sys.platform == "win32" else "adb")
        if exe.is_file():
            return exe
    return which("adb")


def android_platforms(sdk: Path) -> list[int]:
    """API levels installed, e.g. [34, 37]. Directory names carry a point release
    (`android-37.0`) and previews carry a codename, which has no level to report."""
    root = sdk / "platforms"
    if not root.is_dir():
        return []
    out: list[int] = []
    for item in root.iterdir():
        match = re.match(r"android-(\d+)", item.name)
        if match and item.is_dir():
            out.append(int(match.group(1)))
    return sorted(set(out))


# What a build declares it was written for. Google Play takes no new upload that targets less.
ANDROID_TARGET_SDK = 36
# The newest API level the pinned AGP compiles against without complaining.
ANDROID_MAX_COMPILE_SDK = 37
ANDROID_MIN_SDK_TO_COMPILE = 34


def android_compile_sdk(sdk: Path) -> int | None:
    """Which installed platform to build against: the newest one the pinned Gradle plugin understands. A platform newer
    than that makes AGP refuse the build, so it is not a safe fallback.
    """
    usable = [level for level in android_platforms(sdk) if level <= ANDROID_MAX_COMPILE_SDK]
    return max(usable) if usable else None


def android_target_sdk(compile_sdk: int) -> int:
    """`targetSdk` for a build against `compile_sdk`: the one stores ask for, or the platform's own when it is older."""
    return min(ANDROID_TARGET_SDK, compile_sdk)


def android_build_tools(sdk: Path) -> list[str]:
    root = sdk / "build-tools"
    if not root.is_dir():
        return []
    return sorted((item.name for item in root.iterdir() if item.is_dir()), key=_version_key)


def android_build_tool(name: str, sdk: Path | None = None) -> Path | None:
    """One tool out of the newest installed build-tools: `apksigner`, `zipalign`, `aapt2`.

    apksigner is a shell script with a `.bat` beside it on Windows, so the extension is
    tried before the bare name.
    """
    sdk = sdk if sdk is not None else android_sdk()
    if sdk is not None:
        versions = android_build_tools(sdk)
        if versions:
            folder = sdk / "build-tools" / versions[-1]
            suffixes = (".bat", ".exe", "") if sys.platform == "win32" else ("",)
            for suffix in suffixes:
                candidate = folder / f"{name}{suffix}"
                if candidate.is_file():
                    return candidate
    return which(name)


def keytool_path(jdk: Path | None = None) -> Path | None:
    """keytool out of the JDK this machine builds with, else whatever is on PATH."""
    jdk = jdk if jdk is not None else android_jdk(android_sdk())
    if jdk is not None:
        exe = jdk / "bin" / ("keytool.exe" if sys.platform == "win32" else "keytool")
        if exe.is_file():
            return exe
    return which("keytool")


def android_env() -> dict[str, str]:
    """ANDROID_HOME / JAVA_HOME / PATH filled in for Gradle. Stops with the fix if incomplete."""
    sdk = android_sdk()
    if sdk is None:
        raise die(f"Android SDK not found.\n       {ANDROID_HINT}")
    jdk = android_jdk(sdk)
    if jdk is None:
        raise die(
            "JDK 17+ not found. Set JAVA_HOME, or install one:\n"
            "         winget install -e --id EclipseAdoptium.Temurin.17.JDK"
        )
    version = java_version(jdk)
    if version is not None and version < 17:
        raise die(f"{jdk} is Java {version}; AGP 9 needs Java 17 or newer.")

    env = dict(os.environ)
    env["ANDROID_HOME"] = str(sdk)
    env["ANDROID_SDK_ROOT"] = str(sdk)
    env["JAVA_HOME"] = str(jdk)
    extra = [str(jdk / "bin"), str(sdk / "platform-tools")]
    env["PATH"] = os.pathsep.join(extra + [env.get("PATH", "")])
    return env


# Mirrors of Google's Android Maven repository, for machines that cannot reach
# dl.google.com. Suggested, never used unless asked for: see --maven-mirror.
GOOGLE_MAVEN_PROBE = (
    "https://dl.google.com/dl/android/maven2/com/android/application/"
    "com.android.application.gradle.plugin/9.2.1/"
    "com.android.application.gradle.plugin-9.2.1.pom"
)
GOOGLE_MAVEN_MIRRORS = (
    "https://maven.myket.ir",
    "https://maven.aliyun.com/repository/google",
    "https://mirrors.cloud.tencent.com/nexus/repository/maven-public",
    "https://repo.huaweicloud.com/repository/maven",
)


def google_maven_reachable(timeout: float = 8.0) -> bool | None:
    """Whether the Android Gradle plugin can be downloaded from Google.

    None when the check itself could not be made (no network at all), so callers can tell
    "blocked" from "cannot tell" and not cry wolf while offline.
    """
    request = urllib.request.Request(GOOGLE_MAVEN_PROBE, method="HEAD")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return 200 <= response.status < 300
    except urllib.error.HTTPError:
        # A 404 from `Server: downloads` for every path is how the block presents itself.
        return False
    except (urllib.error.URLError, OSError):
        return None


# The Android Gradle plugin version settings.gradle.kts falls back to. Keep the two in step.
AGP_PINNED = "9.2.1"
GRADLE_MODULE_CACHE = Path.home() / ".gradle" / "caches" / "modules-2" / "files-2.1"


def agp_version() -> str:
    return os.environ.get("NATIVE_MIRROR_AGP_VERSION") or AGP_PINNED


def cached_agp_versions() -> list[str]:
    """AGP versions already in the Gradle cache *with their metadata*.

    A machine that has built any Android app usually has some. One of these resolves with
    no network at all, which matters where dl.google.com is unreachable — but only if the
    .pom or .module is cached too: a lone .jar cannot be resolved, and that is the usual
    state for the version the Dioxus CLI pulled in through its own classpath.
    """
    root = GRADLE_MODULE_CACHE / "com.android.tools.build" / "gradle"
    if not root.is_dir():
        return []
    usable: list[str] = []
    for item in root.iterdir():
        if not item.is_dir():
            continue
        suffixes = {child.suffix for child in item.rglob("*") if child.is_file()}
        if ".pom" in suffixes or ".module" in suffixes:
            usable.append(item.name)
    return sorted(usable, key=_version_key)


def gradle_wrapper_version(android_dir: Path) -> str | None:
    properties = android_dir / "gradle" / "wrapper" / "gradle-wrapper.properties"
    if not properties.is_file():
        return None
    match = re.search(
        r"gradle-([0-9][0-9.]*)-(?:bin|all)\.zip",
        properties.read_text(encoding="utf-8"),
    )
    return match.group(1) if match else None


# The client's build.gradle.kts is written for AGP 9, whose DSL differs from AGP 8's.
AGP_SUPPORTED_MAJOR = 9
AGP_MIN_MINOR = 0


def offline_agp_candidates(gradle_version: str | None) -> list[str]:
    """Cached AGP versions this project could actually build with, oldest first.

    Two filters. The DSL: only the pinned AGP's major version matches what app/build.gradle.kts is written for. And
    Gradle: an AGP needs a Gradle at least as new as itself, so a cached AGP newer than the wrapper would be refused —
    suggesting it would just trade one confusing failure for another.
    """
    out: list[str] = []
    gradle = _version_key(gradle_version) if gradle_version else None
    for version in cached_agp_versions():
        parts = _version_key(version)
        if len(parts) < 2 or parts[0] != AGP_SUPPORTED_MAJOR or parts[1] < AGP_MIN_MINOR:
            continue
        if gradle is not None and (len(gradle) < 2 or gradle[0] != parts[0] or gradle[1] < parts[1]):
            continue
        out.append(version)
    return out


def maven_mirror_hint() -> str:
    lines = [
        "dl.google.com does not serve the Android Gradle plugin to this machine, so",
        "       Gradle cannot resolve it. Build through a mirror:",
        "",
    ]
    lines += [f"         --maven-mirror {url}" for url in GOOGLE_MAVEN_MIRRORS]
    lines += [
        "",
        "       Or set it once for every build:",
        "         setx NATIVE_MIRROR_MAVEN_MIRRORS " + GOOGLE_MAVEN_MIRRORS[0],
    ]
    return "\n".join(lines)


def android_devices() -> list[tuple[str, str]]:
    """[(serial, state)] from adb, so `dev` can say what it will install to."""
    adb = adb_path()
    if adb is None:
        return []
    out = capture([str(adb), "devices"])
    devices: list[tuple[str, str]] = []
    for line in out.splitlines()[1:]:
        parts = line.split()
        if len(parts) >= 2:
            devices.append((parts[0], parts[1]))
    return devices


# --- Linux -------------------------------------------------------------------------------------

LINUX_PACKAGES = {
    "apt": "build-essential pkg-config libgtk-3-dev libwebkit2gtk-4.1-dev",
    "dnf": "gcc pkgconf-pkg-config gtk3-devel webkit2gtk4.1-devel",
    "pacman": "base-devel gtk3 webkit2gtk-4.1",
}


def linux_webkit_package() -> str | None:
    """webkit2gtk-4.1, or 4.0 on older distributions. None if neither is installed."""
    for name in ("webkit2gtk-4.1", "webkit2gtk-4.0"):
        if pkg_config_exists(name):
            return name
    return None


def pkg_config_exists(name: str) -> bool:
    if which("pkg-config") is None:
        return False
    return (
        subprocess.run(
            ["pkg-config", "--exists", name], capture_output=True, text=True, check=False
        ).returncode
        == 0
    )


def pkg_config(names: list[str], flag: str) -> list[str]:
    out = capture(["pkg-config", flag, *names])
    if not out:
        raise die(f"pkg-config {flag} failed for: {' '.join(names)}")
    return out.split()


def linux_install_hint() -> str:
    for manager, packages in LINUX_PACKAGES.items():
        if which(manager):
            prefix = "sudo apt install" if manager == "apt" else f"sudo {manager} install"
            if manager == "pacman":
                prefix = "sudo pacman -S"
            return f"{prefix} {packages}"
    return "install gcc, pkg-config, GTK 3 and WebKitGTK 4.1 development packages"


# --- Apple -------------------------------------------------------------------------------------


def xcode_select() -> Path | None:
    out = capture(["xcode-select", "-p"])
    return Path(out) if out and Path(out).is_dir() else None


def clang_path() -> Path | None:
    return which("clang")


def xcodebuild_path() -> Path | None:
    return which("xcodebuild")


def ios_simulators() -> list[str]:
    out = capture(["xcrun", "simctl", "list", "devices", "available"])
    return [line.strip() for line in out.splitlines() if "iPhone" in line]


def macos_sdk_path(sdk: str = "macosx") -> str | None:
    return capture(["xcrun", "--sdk", sdk, "--show-sdk-path"]) or None


def host_arch() -> str:
    machine = host_platform.machine().lower()
    if machine in {"arm64", "aarch64"}:
        return "arm64"
    if machine in {"amd64", "x86_64"}:
        return "x64"
    return machine
