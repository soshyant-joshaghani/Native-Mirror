"""What every client build needs: the resolved target, the output folder, and the config
values that go into its templates.

`build` and `dev` differ only in a flag here. Each platform module reads the context and
decides what that means for its own toolchain.
"""

from __future__ import annotations

import shutil
from dataclasses import dataclass
from pathlib import Path

from lib.config import COLOR_MODES, COLOR_ROLES, App, is_light
from lib.paths import ROOT, client_dir, dist_dir, generated_dir
from lib.render import c_string, render
from lib.shell import die, echo

OFFLINE_TEMPLATE = ROOT / "shared" / "offline.html.tmpl"


@dataclass
class Target:
    """One app for one platform, plus how this run differs from the last."""

    app: App
    platform: dict
    dev: bool
    fmt: str
    # Android signing: which recorded key (sideload, play, debug), or a keystore file
    # named outright. Both empty means the default key when it exists, else the debug key.
    key: str | None = None
    keystore: str | None = None
    keystore_pass: str | None = None
    key_alias: str | None = None
    team: str | None = None
    codesign: str | None = None
    device: str | None = None
    keep: bool = False
    maven_mirrors: tuple[str, ...] = ()
    # Set when a URL was given on the command line instead of app.json's.
    url_override: bool = False
    # --render: write every generated file, then stop before the compiler. Lets you
    # read exactly what a build would bake in, and needs no toolchain and no network.
    render_only: bool = False
    # Set by `publish`: the store this artifact is for. It gets its own folder in dist/.
    store: str = ""

    @property
    def platform_id(self) -> str:
        return self.platform["id"]

    @property
    def mode(self) -> str:
        return "dev" if self.dev else "build"

    @property
    def source(self) -> Path:
        return client_dir(self.platform["dir"])

    @property
    def generated(self) -> Path:
        return generated_dir(self.platform["dir"])

    @property
    def out(self) -> Path:
        return dist_dir(self.app.id, self.platform_id, self.store)

    def fresh_generated(self) -> Path:
        """A clean .generated/ — stale rendered config is worse than a slow rebuild."""
        if self.generated.exists() and not self.keep:
            shutil.rmtree(self.generated, ignore_errors=True)
        self.generated.mkdir(parents=True, exist_ok=True)
        return self.generated

    def fresh_out(self) -> Path:
        self.out.mkdir(parents=True, exist_ok=True)
        return self.out

    def banner(self) -> None:
        app = self.app
        echo("")
        echo(f"  {self.mode} {self.platform['label']}  ·  {app.name}")
        echo(f"  {app.url}")
        detail = f"  {app.bundle_id}  v{app.version} ({app.version_code})  ->  {self.fmt}"
        if self.url_override:
            detail += "   [one-off URL, app.json unchanged]"
        echo(detail)
        if self.platform.get("status") != "ready":
            echo("")
            echo(
                f"  warning: {self.platform['label']} is {self.platform['status']} — written but "
                f"never compiled.\n"
                f"           If it builds, say so in __ctrl__/platforms.json."
            )
        echo("")

    def check_format(self) -> None:
        allowed = self.platform.get("formats", [])
        if self.fmt not in allowed:
            raise die(
                f"{self.platform['label']} cannot produce {self.fmt!r}. "
                f"Formats: {', '.join(allowed)}"
            )


def ink(color: str) -> str:
    """Text that reads on `color`."""
    return "#101014" if is_light(color) else "#eceef5"


def color_values(app: App) -> dict[str, str]:
    """`light_surface` (#rrggbb) and `light_surface_hex` (rrggbb, for a 0x literal), for every mode and role."""
    values: dict[str, str] = {}
    for mode in COLOR_MODES:
        for role in COLOR_ROLES:
            color = app.colors[mode][role]
            values[f"{mode}_{role}"] = color
            values[f"{mode}_{role}_hex"] = color.lstrip("#")
    return values


def offline_page(app: App) -> str:
    """The offline page for this app, shared by every client."""
    if not OFFLINE_TEMPLATE.is_file():
        raise die(f"missing {OFFLINE_TEMPLATE}")
    return render(
        OFFLINE_TEMPLATE.read_text(encoding="utf-8"),
        {
            "name": app.name,
            "host": app.host,
            "url": app.url,
            **color_values(app),
            **{f"{mode}_text": ink(app.colors[mode]["background"]) for mode in COLOR_MODES},
            **{f"{mode}_on_primary": ink(app.colors[mode]["primary"]) for mode in COLOR_MODES},
        },
    )


def user_agent(target: Target) -> str:
    """The user agent this build adds to its webview's: the app's own product, then where the build came from.

    `HeroMirror/1.0 MirrorStore/myket MirrorPlatform/android`. The site reads the two extra products to tell a
    store listing from the direct download (`direct` for any build `publish` did not make) and one system from
    another, without a bridge or a query string, so it can show a Myket page in Myket and not in Steam. Empty when
    the app has no suffix: then the webview's own agent goes out untouched.
    """
    if not target.app.user_agent_suffix:
        return ""
    store = target.store or "direct"
    return f"{target.app.user_agent_suffix} MirrorStore/{store} MirrorPlatform/{target.platform_id}"


def base_values(target: Target) -> dict[str, object]:
    """Config every client template wants, in language-neutral form.

    A platform module adds its own spellings for lists and booleans on top of this.
    """
    app = target.app
    return {
        "app_id": app.id,
        "app_name": app.name,
        "product": app.product,
        "url": app.url,
        "host": app.host,
        "origin": app.origin,
        "scheme": app.scheme,
        "bundle_id": app.bundle_id,
        "version": app.version,
        "version_code": app.version_code,
        "user_agent_suffix": user_agent(target),
        **color_values(app),
        "window_width": int(app.window["width"]),
        "window_height": int(app.window["height"]),
        "window_min_width": int(app.window["min_width"]),
        "window_min_height": int(app.window["min_height"]),
        "offline_html_c": c_string(offline_page(app)),
    }


def devtools_on(target: Target) -> bool:
    """dev always has the inspector; a release build only if the app asked for it."""
    return target.dev or target.app.devtools


def rendered(target: Target, folder: Path | None = None) -> None:
    """What --render prints instead of building."""
    root = folder or target.generated
    echo("")
    echo(f"  rendered, not built: {root}")
    if not root.exists():
        echo("  (nothing was generated)")
        echo("")
        return
    for item in sorted(root.rglob("*")):
        if item.is_file():
            echo(f"    {item.relative_to(root).as_posix():<44} {item.stat().st_size:>8,} bytes")
    echo("")


def report(target: Target, artifact: Path) -> None:
    size = artifact.stat().st_size if artifact.is_file() else sum(
        item.stat().st_size for item in artifact.rglob("*") if item.is_file()
    )
    echo("")
    echo(f"  {artifact}")
    echo(f"  {size / 1024:,.0f} KB")
    echo("")
