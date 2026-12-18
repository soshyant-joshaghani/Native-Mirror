"""The copy's own native code: `extensions/<platform>/`.

An extension is code a copy adds to the shell, such as the installer kit. It lives in
`extensions/<platform>/`, which `update` never reads or writes, and describes itself in
one manifest per platform, `extensions/<platform>/<name>.extension.json`:

    {
      "name": "installer",
      "version": "0.1.0",
      "config": "installer",                    the app.json field it reads (optional)
      "class": "app.example.Ext",               android: implements MirrorExtension
      "java": "java",                           android: the folder of its Java sources (default java)
      "permissions": ["android.permission.X"],  android: added to the manifest
      "manifest": "ext.manifest.xml",           android: a fragment put inside <manifest>, e.g. <queries>
      "application": "ext.application.xml",     android: a fragment put inside <application>
      "sources": ["ext/*.cpp"],                 windows, macos, ios: compiled in
      "register": "ExtRegister",                windows, macos, ios: void ExtRegister(void)
      "libs": ["winhttp.lib"],                  windows: linked in
      "frameworks": ["Security"]                macos, ios: linked in
    }

A build compiles extensions in only when the store entry it is built for says
`"extensions": true` (see stores.json). The shell routes a channel request to the
extension that registered its op; an unknown op is answered `unknown_op`.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from lib.paths import ROOT
from lib.shell import die

EXTENSIONS = ROOT / "extensions"
MANIFEST_SUFFIX = ".extension.json"

# What each platform's manifest may say. Anything else is a typo, and refused.
COMMON_KEYS = {"_comment", "name", "version", "config"}
PLATFORM_KEYS = {
    "android": {"class", "java", "permissions", "manifest", "application"},
    "windows": {"sources", "register", "libs"},
    "macos": {"sources", "register", "frameworks"},
    "ios": {"sources", "register", "frameworks"},
    "linux": set(),
}

NAME = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")
JAVA_CLASS = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)+$")
C_SYMBOL = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
PERMISSION = re.compile(r"^[A-Za-z_][A-Za-z0-9_.]*$")
LIBRARY = re.compile(r"^[A-Za-z0-9_.-]+\.lib$")
FRAMEWORK = re.compile(r"^[A-Za-z0-9_]+$")


@dataclass
class Extension:
    name: str
    platform: str
    folder: Path
    manifest: dict = field(default_factory=dict)

    @property
    def config(self) -> str:
        return self.manifest.get("config", "")

    @property
    def version(self) -> str:
        return self.manifest.get("version", "")

    def sources(self) -> list[Path]:
        """Every file the manifest's `sources` globs match, inside extensions/<platform>/."""
        out: list[Path] = []
        for pattern in self.manifest.get("sources", []):
            matched = sorted(self.folder.glob(pattern))
            if not matched:
                raise die(f"{self.where}: `sources` {pattern!r} matches no file")
            for item in matched:
                if not item.resolve().is_relative_to(self.folder.resolve()):
                    raise die(f"{self.where}: {pattern!r} reaches outside {self.folder}")
                if item.is_file() and item not in out:
                    out.append(item)
        return out

    @property
    def where(self) -> str:
        return f"extensions/{self.platform}/{self.name}{MANIFEST_SUFFIX}"


def _list(manifest: dict, key: str, pattern: re.Pattern[str], where: str) -> None:
    value = manifest.get(key, [])
    if not isinstance(value, list) or not all(isinstance(v, str) and pattern.match(v) for v in value):
        raise die(f"{where}: `{key}` should be a list of names like {pattern.pattern}")


def _validate(platform: str, path: Path, manifest: object) -> Extension:
    where = f"extensions/{platform}/{path.name}"
    if not isinstance(manifest, dict):
        raise die(f"{where} should hold one JSON object")
    unknown = set(manifest) - COMMON_KEYS - PLATFORM_KEYS[platform]
    if unknown:
        raise die(f"{where}: unknown field(s) for {platform}: {', '.join(sorted(unknown))}")
    name = manifest.get("name", "")
    if not isinstance(name, str) or not NAME.match(name) or path.name != name + MANIFEST_SUFFIX:
        raise die(f"{where}: `name` must be a short lowercase id, and the file named <name>{MANIFEST_SUFFIX}")
    config = manifest.get("config", "")
    if config and (not isinstance(config, str) or not NAME.match(config)):
        raise die(f"{where}: `config` names one app.json field")

    if platform == "android":
        if not isinstance(manifest.get("class"), str) or not JAVA_CLASS.match(manifest["class"]):
            raise die(f"{where}: `class` is the fully qualified class that implements MirrorExtension")
        java = manifest.get("java", "java")
        folder = path.parent.resolve()
        if not isinstance(java, str) or not (folder / java).is_dir() or not (folder / java).resolve().is_relative_to(folder):
            raise die(f"{where}: `java` names the folder of its Java sources, beside the manifest")
        _list(manifest, "permissions", PERMISSION, where)
        for key in ("manifest", "application"):
            fragment = manifest.get(key)
            if fragment is not None and (not isinstance(fragment, str) or not (path.parent / fragment).is_file()):
                raise die(f"{where}: `{key}` names an XML fragment file beside it")
    elif platform in ("windows", "macos", "ios"):
        sources = manifest.get("sources")
        if not isinstance(sources, list) or not sources or not all(isinstance(s, str) for s in sources):
            raise die(f"{where}: `sources` is a list of file patterns, relative to extensions/{platform}/")
        if not isinstance(manifest.get("register"), str) or not C_SYMBOL.match(manifest["register"]):
            raise die(f"{where}: `register` is the C function that registers its ops: void Name(void)")
        if platform == "windows":
            _list(manifest, "libs", LIBRARY, where)
        else:
            _list(manifest, "frameworks", FRAMEWORK, where)
    return Extension(name=name, platform=platform, folder=path.parent, manifest=manifest)


def found(platform: str) -> list[Extension]:
    """The extensions this copy holds for one platform, in name order."""
    folder = EXTENSIONS / platform
    if platform not in PLATFORM_KEYS or not folder.is_dir():
        return []
    out = []
    for path in sorted(folder.glob("*" + MANIFEST_SUFFIX)):
        try:
            manifest = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as err:
            raise die(f"cannot read extensions/{platform}/{path.name}: {err}") from None
        out.append(_validate(platform, path, manifest))
    return out


def config_fields() -> set[str]:
    """The app.json fields some extension of this copy reads, on any platform."""
    fields: set[str] = set()
    for platform in PLATFORM_KEYS:
        for extension in found(platform):
            if extension.config:
                fields.add(extension.config)
    return fields
