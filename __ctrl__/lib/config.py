"""The app, and the platforms it can be built for.

One checkout of this kit mirrors one site. Everything about it lives in
`__ctrl__/static/app.json`, next to the `icon.png` it is drawn from — so configuring a
product is editing one file, and `setup` writes that file for you the first time.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

from lib.env import env_value, product_value
from lib.extensions import config_fields
from lib.paths import APP_FILE, ICON_FILE, PLATFORMS_FILE
from lib.shell import CTRL_NAME, die, host_os

# Short ids people actually type, and the ones the sibling kits use.
PLATFORM_ALIASES = {
    "win": "windows",
    "win32": "windows",
    "mac": "macos",
    "osx": "macos",
    "droid": "android",
    "iphone": "ios",
    "gtk": "linux",
}

JAVA_KEYWORDS = {
    "abstract", "assert", "boolean", "break", "byte", "case", "catch", "char", "class",
    "const", "continue", "default", "do", "double", "else", "enum", "extends", "final",
    "finally", "float", "for", "goto", "if", "implements", "import", "instanceof", "int",
    "interface", "long", "native", "new", "package", "private", "protected", "public",
    "return", "short", "static", "strictfp", "super", "switch", "synchronized", "this",
    "throw", "throws", "transient", "try", "void", "volatile", "while", "in", "is",
}

DEFAULT_WINDOW = {
    "width": 1280,
    "height": 860,
    "min_width": 420,
    "min_height": 520,
    "remember": True,
}
# The app's colours, one set for each mode of the device: the window behind the page, the system bars and title bar,
# and the accent (progress line, buttons of the offline page).
COLOR_MODES = ("light", "dark")
COLOR_ROLES = ("background", "surface", "primary")
DEFAULT_COLORS = {
    "light": {"background": "#fafafa", "surface": "#ffffff", "primary": "#0ea5e9"},
    "dark": {"background": "#09090b", "surface": "#18181b", "primary": "#0ea5e9"},
}


# --- platforms ---------------------------------------------------------------------------------


def load_platforms() -> list[dict]:
    return json.loads(PLATFORMS_FILE.read_text(encoding="utf-8"))["platforms"]


def platform_ids() -> list[str]:
    return [item["id"] for item in load_platforms()]


def get_platform(platform_id: str) -> dict:
    wanted = PLATFORM_ALIASES.get(platform_id.lower(), platform_id.lower())
    for item in load_platforms():
        if item["id"] == wanted:
            return item
    raise die(f"unknown platform {platform_id!r}. Known: {', '.join(platform_ids())}")


def buildable_here(platform: dict) -> bool:
    return host_os() in platform.get("hosts", [])


def require_buildable(platform: dict, verb: str) -> None:
    if not buildable_here(platform):
        hosts = ", ".join(platform.get("hosts", []))
        raise die(
            f"{platform['label']} can only {verb} on {hosts}; this machine is {host_os()}.\n"
            f"       See: {CTRL_NAME} list"
        )


# --- helpers -----------------------------------------------------------------------------------


def slug(value: str) -> str:
    out = re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")
    return out or "mirror"


def _java_label(value: str) -> str:
    out = re.sub(r"[^a-z0-9]", "", value.lower())
    if not out:
        return "app"
    if out[0].isdigit() or out in JAVA_KEYWORDS:
        out = "a" + out
    return out


def host_of(url: str) -> str:
    host = (urlparse(url).hostname or "").lower()
    if not host:
        raise die(f"{url!r} has no host. A URL looks like https://example.com")
    return host


def bare_host(url: str) -> str:
    host = host_of(url)
    return host.removeprefix("www.")


def bundle_id_from_url(url: str) -> str:
    labels = [_java_label(part) for part in bare_host(url).split(".") if part]
    return ".".join(reversed(labels)) + ".mirror"


def parse_color(value: str, *, what: str = "color") -> tuple[int, int, int]:
    text = value.strip().lstrip("#")
    if len(text) == 3:
        text = "".join(ch * 2 for ch in text)
    if len(text) != 6 or not re.fullmatch(r"[0-9a-fA-F]{6}", text):
        raise die(f"{what} {value!r} is not a #RRGGBB hex colour")
    return int(text[0:2], 16), int(text[2:4], 16), int(text[4:6], 16)


def is_light(color: str) -> bool:
    """Whether dark ink reads on this colour."""
    red, green, blue = parse_color(color)
    return (0.299 * red + 0.587 * green + 0.114 * blue) / 255 >= 0.6


def color_env_key(mode: str, role: str) -> str:
    """MIRROR_DARK_PRIMARY and friends."""
    return f"MIRROR_{mode}_{role}".upper()


def resolve_colors(raw: object) -> dict[str, dict[str, str]]:
    """app.json's `colors` over the defaults, and an env key over both."""
    given = raw or {}
    if not isinstance(given, dict) or set(given) - set(COLOR_MODES):
        raise die(f"colors holds {' and '.join(COLOR_MODES)}, nothing else")
    out: dict[str, dict[str, str]] = {}
    for mode in COLOR_MODES:
        values = given.get(mode) or {}
        if not isinstance(values, dict) or set(values) - set(COLOR_ROLES):
            raise die(f"colors.{mode} holds {', '.join(COLOR_ROLES)}, nothing else")
        out[mode] = {}
        for role in COLOR_ROLES:
            key = color_env_key(mode, role)
            override = env_value(key) or product_value(key)
            value = str(override or values.get(role) or DEFAULT_COLORS[mode][role])
            red, green, blue = parse_color(value, what=key if override else f"colors.{mode}.{role}")
            out[mode][role] = f"#{red:02x}{green:02x}{blue:02x}"
    return out


def is_url(spec: str) -> bool:
    return spec.startswith(("http://", "https://"))


def normalise_url(spec: str) -> str:
    """Accept example.com as well as https://example.com, and drop a bare trailing slash."""
    url = spec if is_url(spec) else f"https://{spec}"
    parsed = urlparse(url)
    if not parsed.hostname:
        raise die(f"{spec!r} is not a URL. A URL looks like https://example.com")
    if parsed.path in ("", "/") and not parsed.query:
        return url.rstrip("/")
    return url


# --- the app -----------------------------------------------------------------------------------


@dataclass
class App:
    """The resolved app. Every field is filled in; the client templates read these."""

    id: str
    url: str
    name: str
    bundle_id: str
    version: str
    version_code: int
    colors: dict[str, dict[str, str]]
    user_agent_suffix: str
    scheme: str
    deep_link_hosts: list[str]
    allow_hosts: list[str]
    external_hosts: list[str]
    push: bool
    orientation: str
    fullscreen: bool
    zoom: bool
    context_menu: bool
    devtools: bool
    window: dict
    # The app.json blocks this copy's extensions read (`installer`, ...), by field name. Only fields an extension in
    # extensions/ claims are allowed; the kit itself never looks inside them.
    extension_config: dict[str, dict]

    @property
    def icon(self) -> Path:
        """Always static/icon.png. Replace that file to change every platform's icon."""
        return ICON_FILE

    @property
    def host(self) -> str:
        return host_of(self.url)

    @property
    def origin(self) -> str:
        """scheme://host[:port], lowercased, the default port left out: the one origin the channel answers."""
        parsed = urlparse(self.url)
        scheme = parsed.scheme.lower()
        port = parsed.port
        default = {"http": 80, "https": 443}.get(scheme)
        suffix = f":{port}" if port is not None and port != default else ""
        return f"{scheme}://{self.host}{suffix}"

    @property
    def internal_hosts(self) -> list[str]:
        """Hosts that stay inside the app: its own, plus allow_hosts, minus external_hosts."""
        blocked = {h.lower() for h in self.external_hosts}
        seen: list[str] = []
        for item in [self.host, *self.allow_hosts]:
            item = item.lower().lstrip(".")
            if item and item not in seen and item not in blocked:
                seen.append(item)
        return seen

    @property
    def product(self) -> str:
        """A filename-safe product name: Example.exe, not My Example App.exe."""
        out = re.sub(r"[^A-Za-z0-9._-]+", "", self.name.title().replace(" ", ""))
        return out or self.id

    @property
    def icon_background(self) -> str:
        """The tile behind the icon, the same in both modes."""
        return self.colors["dark"]["background"]


FLAG_FIELDS = {"push", "fullscreen", "zoom", "context_menu", "devtools"}
LIST_FIELDS = {"deep_link_hosts", "allow_hosts", "external_hosts"}
TEXT_FIELDS = {
    "id", "name", "url", "bundle_id", "version", "user_agent_suffix", "scheme", "orientation",
}
KNOWN_FIELDS = {"version_code", "colors", "window", *TEXT_FIELDS, *FLAG_FIELDS, *LIST_FIELDS}

# The order app.json is written in: identity, then what it mirrors, then look, then
# behaviour. Readable top to bottom rather than alphabetical.
FIELD_ORDER = [
    "id", "name", "url",
    "bundle_id", "version", "version_code",
    "colors",
    "scheme", "user_agent_suffix",
    "deep_link_hosts", "allow_hosts", "external_hosts",
    "push", "orientation", "fullscreen", "zoom", "context_menu", "devtools",
    "window",
]


def template(url: str, *, name: str | None = None) -> dict:
    """A complete app.json for a URL, with every field written out explicitly.

    Nothing is left implicit on purpose: the file is the documentation of what this build
    will be, and a field you can see is a field you can change.
    """
    url = normalise_url(url)
    stem = bare_host(url)
    # The first label, not the whole host: "example", not "example-com". This kit holds
    # one app, so the id has nothing to be unique against, and it is what names the dist
    # folder, the profile directory, the registry key and the Linux desktop entry.
    short = slug(stem.split(".")[0])
    app_name = name or stem.split(".")[0].title()
    ua_stem = re.sub(r"[^A-Za-z0-9]", "", app_name.title()) or "Mirror"
    hosts = [host_of(url)]
    if host_of(url) == stem:
        hosts.append("www." + stem)

    return {
        "id": short,
        "name": app_name,
        "url": url,
        "bundle_id": bundle_id_from_url(url),
        "version": "0.1.0",
        "version_code": 1,
        "colors": {mode: dict(DEFAULT_COLORS[mode]) for mode in COLOR_MODES},
        "scheme": short,
        "user_agent_suffix": f"{ua_stem}Mirror/0.1.0",
        "deep_link_hosts": hosts,
        "allow_hosts": [],
        "external_hosts": [],
        "push": False,
        "orientation": "any",
        "fullscreen": False,
        "zoom": False,
        "context_menu": False,
        "devtools": False,
        "window": dict(DEFAULT_WINDOW),
    }


def app_configured() -> bool:
    return APP_FILE.is_file() and APP_FILE.read_text(encoding="utf-8").strip() not in ("", "{}")


def load_app_file() -> dict:
    if not APP_FILE.is_file():
        raise die(
            f"no app configured: {APP_FILE} does not exist.\n"
            f"       Run:  {CTRL_NAME} setup https://example.com"
        )
    text = APP_FILE.read_text(encoding="utf-8").strip()
    if not text:
        raise die(
            f"{APP_FILE.name} is empty.\n"
            f"       Run:  {CTRL_NAME} setup https://example.com"
        )
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise die(f"{APP_FILE} is not valid JSON: {exc}") from None
    if not isinstance(data, dict):
        raise die(f"{APP_FILE} should hold one object, not a {type(data).__name__}")
    return data


def save_app_file(data: dict) -> None:
    """Write app.json in FIELD_ORDER, so hand edits and ctrl edits agree on the layout."""
    ordered = {key: data[key] for key in FIELD_ORDER if key in data}
    ordered.update({key: value for key, value in data.items() if key not in ordered})
    APP_FILE.parent.mkdir(parents=True, exist_ok=True)
    APP_FILE.write_text(json.dumps(ordered, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def coerce(key: str, value: object) -> object:
    """Turn a command-line string into the type the field wants."""
    if key in FLAG_FIELDS:
        if isinstance(value, bool):
            return value
        text = str(value).strip().lower()
        if text in {"true", "yes", "on", "1"}:
            return True
        if text in {"false", "no", "off", "0"}:
            return False
        raise die(f"{key}={value!r} is not true or false")
    if key in LIST_FIELDS and isinstance(value, str):
        return [part.strip() for part in value.split(",") if part.strip()]
    if key == "version_code":
        try:
            return int(value)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            raise die(f"version_code={value!r} is not a whole number") from None
    return value


def build_app(raw: dict) -> App:
    claimed = config_fields()
    unknown = set(raw) - KNOWN_FIELDS - claimed - {"_comment"}
    if unknown:
        raise die(
            f"app.json has unknown field(s): {', '.join(sorted(unknown))}.\n"
            f"       See __docs__/app.md for every field; a field an extension reads needs that\n"
            f"       extension in extensions/."
        )
    for key in claimed & set(raw):
        if not isinstance(raw[key], dict):
            raise die(f"app.json `{key}` is read by an extension and should be an object")
    if not raw.get("url"):
        raise die(f"app.json has no url.\n       Run:  {CTRL_NAME} app set url=https://example.com")

    url = normalise_url(str(raw["url"]))
    app_id = slug(str(raw.get("id") or bare_host(url).split(".")[0]))
    name = str(raw.get("name") or bare_host(url).split(".")[0].title())
    version = str(raw.get("version") or "0.1.0")

    ua_stem = re.sub(r"[^A-Za-z0-9]", "", name.title()) or "Mirror"
    ua = raw.get("user_agent_suffix")
    ua = f"{ua_stem}Mirror/{version}" if ua is None else str(ua)

    orientation = str(raw.get("orientation") or "any").lower()
    if orientation not in {"any", "portrait", "landscape"}:
        raise die(f"orientation {orientation!r} is not any, portrait, or landscape")

    window = dict(DEFAULT_WINDOW)
    window.update(raw.get("window") or {})

    return App(
        id=app_id,
        url=url,
        name=name,
        bundle_id=str(raw.get("bundle_id") or bundle_id_from_url(url)),
        version=version,
        version_code=int(raw.get("version_code") or 1),
        colors=resolve_colors(raw.get("colors")),
        user_agent_suffix=ua,
        scheme=slug(str(raw.get("scheme") or app_id)),
        deep_link_hosts=[h.lower() for h in (raw.get("deep_link_hosts") or [host_of(url)])],
        allow_hosts=[h.lower() for h in (raw.get("allow_hosts") or [])],
        external_hosts=[h.lower() for h in (raw.get("external_hosts") or [])],
        push=bool(raw.get("push", False)),
        orientation=orientation,
        fullscreen=bool(raw.get("fullscreen", False)),
        zoom=bool(raw.get("zoom", False)),
        context_menu=bool(raw.get("context_menu", False)),
        devtools=bool(raw.get("devtools", False)),
        window=window,
        extension_config={key: raw[key] for key in sorted(claimed & set(raw))},
    )


def resolve_app(
    url_override: str | None = None, overrides: dict | None = None, store_app: dict | None = None
) -> App:
    """The configured app: app.json, then a store entry's `app` fields (shallow, one field replaces the whole
    field), then any one-off command-line overrides."""
    raw = load_app_file()
    if store_app:
        raw = {**raw, **store_app}
    if url_override:
        raw = {**raw, "url": normalise_url(url_override)}
    for key, value in (overrides or {}).items():
        if value is not None:
            raw[key] = coerce(key, value)
    app = build_app(raw)
    if not ICON_FILE.is_file():
        raise die(
            f"no icon: {ICON_FILE} is missing.\n"
            f"       Put a 1024x1024 PNG there, or run:  {CTRL_NAME} setup --reset-icon"
        )
    return app
