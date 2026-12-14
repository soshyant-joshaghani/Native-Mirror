"""One 1024x1024 PNG in, every platform's icon format out.

`setup` derives them into __ctrl__/static/icons/<platform>/, beside the icon.png they
came from, and the builds copy from there. So the repo carries one PNG rather than forty
resized copies, and what each platform will actually ship is sitting there to look at.

Replace static/icon.png and the next command regenerates everything: the generated tree
is rebuilt whenever it is older than its source.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from lib.paths import icons_dir
from lib.shell import die, echo

try:
    from PIL import Image, ImageDraw
except ImportError:  # pragma: no cover - requirements.txt installs it
    raise die("Pillow is missing. Delete __ctrl__/.venv and run the command again.") from None

# Windows .ico: every size the shell asks for, from the taskbar to the alt-tab card.
ICO_SIZES = (16, 24, 32, 48, 64, 128, 256)

# Android launcher densities: (directory suffix, legacy px, adaptive canvas px).
ANDROID_DENSITIES = (
    ("mdpi", 48, 108),
    ("hdpi", 72, 162),
    ("xhdpi", 96, 216),
    ("xxhdpi", 144, 324),
    ("xxxhdpi", 192, 432),
)

# Adaptive icons are masked to a shape inside the middle 72/108 of the canvas.
ADAPTIVE_SAFE = 72 / 108

FREEDESKTOP_SIZES = (16, 24, 32, 48, 64, 128, 256, 512)

MACOS_ICONSET = (
    ("icon_16x16.png", 16),
    ("icon_16x16@2x.png", 32),
    ("icon_32x32.png", 32),
    ("icon_32x32@2x.png", 64),
    ("icon_128x128.png", 128),
    ("icon_128x128@2x.png", 256),
    ("icon_256x256.png", 256),
    ("icon_256x256@2x.png", 512),
    ("icon_512x512.png", 512),
    ("icon_512x512@2x.png", 1024),
)

# iOS asset catalogue: (filename, px, idiom, size pt, scale).
IOS_ICONS = (
    ("icon-20@2x.png", 40, "iphone", "20x20", "2x"),
    ("icon-20@3x.png", 60, "iphone", "20x20", "3x"),
    ("icon-29@2x.png", 58, "iphone", "29x29", "2x"),
    ("icon-29@3x.png", 87, "iphone", "29x29", "3x"),
    ("icon-40@2x.png", 80, "iphone", "40x40", "2x"),
    ("icon-40@3x.png", 120, "iphone", "40x40", "3x"),
    ("icon-60@2x.png", 120, "iphone", "60x60", "2x"),
    ("icon-60@3x.png", 180, "iphone", "60x60", "3x"),
    ("icon-1024.png", 1024, "ios-marketing", "1024x1024", "1x"),
)


def load_source(path: Path) -> Image.Image:
    try:
        image = Image.open(path)
    except OSError as exc:
        raise die(f"cannot read icon {path}: {exc}") from None
    image = image.convert("RGBA")
    if image.width != image.height:
        side = min(image.width, image.height)
        left = (image.width - side) // 2
        top = (image.height - side) // 2
        image = image.crop((left, top, left + side, top + side))
    if image.width < 256:
        echo(f"warning: {path.name} is only {image.width}px; 1024x1024 gives crisp icons")
    return image


def _scaled(image: Image.Image, size: int) -> Image.Image:
    return image.resize((size, size), Image.LANCZOS)


def _write(image: Image.Image, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    image.save(target, format="PNG")


# --- per platform ------------------------------------------------------------------------------


def windows_ico(source: Path, target: Path) -> Path:
    image = load_source(source)
    target.parent.mkdir(parents=True, exist_ok=True)
    biggest = _scaled(image, max(ICO_SIZES))
    biggest.save(target, format="ICO", sizes=[(s, s) for s in ICO_SIZES])
    return target


def android_icons(source: Path, res_dir: Path, *, background: str) -> None:
    """Legacy square + round launcher bitmaps, plus the adaptive foreground and its XML."""
    image = load_source(source)
    for suffix, legacy, canvas in ANDROID_DENSITIES:
        folder = res_dir / f"mipmap-{suffix}"
        square = _scaled(image, legacy)
        _write(square, folder / "ic_launcher.png")
        _write(_round(square), folder / "ic_launcher_round.png")

        inner = int(canvas * ADAPTIVE_SAFE)
        foreground = Image.new("RGBA", (canvas, canvas), (0, 0, 0, 0))
        offset = (canvas - inner) // 2
        foreground.paste(_scaled(image, inner), (offset, offset))
        _write(foreground, folder / "ic_launcher_foreground.png")

    anydpi = res_dir / "mipmap-anydpi-v26"
    anydpi.mkdir(parents=True, exist_ok=True)
    adaptive = (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<adaptive-icon xmlns:android="http://schemas.android.com/apk/res/android">\n'
        '    <background android:drawable="@color/ic_launcher_background" />\n'
        '    <foreground android:drawable="@mipmap/ic_launcher_foreground" />\n'
        "</adaptive-icon>\n"
    )
    (anydpi / "ic_launcher.xml").write_text(adaptive, encoding="utf-8")
    (anydpi / "ic_launcher_round.xml").write_text(adaptive, encoding="utf-8")

    values = res_dir / "values"
    values.mkdir(parents=True, exist_ok=True)
    (values / "ic_launcher_background.xml").write_text(
        '<?xml version="1.0" encoding="utf-8"?>\n'
        "<resources>\n"
        f'    <color name="ic_launcher_background">{background}</color>\n'
        "</resources>\n",
        encoding="utf-8",
    )

    # A notification needs a flat white silhouette; Android tints it anyway.
    for suffix, legacy, _ in ANDROID_DENSITIES:
        _write(
            _silhouette(_scaled(image, max(24, legacy // 2))),
            res_dir / f"drawable-{suffix}" / "ic_notification.png",
        )


def msix_logos(source: Path, assets: Path) -> None:
    """The three pictures a Store package must carry, by the names AppxManifest.xml uses."""
    image = load_source(source)
    for name, size in (("StoreLogo", 50), ("Square44x44Logo", 44), ("Square150x150Logo", 150)):
        _write(_scaled(image, size), assets / f"{name}.png")


def _round(image: Image.Image) -> Image.Image:
    mask = Image.new("L", image.size, 0)
    ImageDraw.Draw(mask).ellipse((0, 0, image.width - 1, image.height - 1), fill=255)
    out = Image.new("RGBA", image.size, (0, 0, 0, 0))
    out.paste(image, (0, 0), mask)
    return out


def _silhouette(image: Image.Image) -> Image.Image:
    """White where the icon is opaque, transparent elsewhere."""
    alpha = image.getchannel("A")
    out = Image.new("RGBA", image.size, (255, 255, 255, 0))
    out.putalpha(alpha)
    return out


def linux_icons(source: Path, target_dir: Path, app_id: str) -> None:
    image = load_source(source)
    for size in FREEDESKTOP_SIZES:
        _write(
            _scaled(image, size),
            target_dir / "hicolor" / f"{size}x{size}" / "apps" / f"{app_id}.png",
        )


def macos_iconset(source: Path, target_dir: Path) -> Path:
    """An .iconset directory; `iconutil` on macOS turns it into the .icns at build time."""
    image = load_source(source)
    iconset = target_dir / "AppIcon.iconset"
    for name, size in MACOS_ICONSET:
        _write(_scaled(image, size), iconset / name)
    return iconset


def ios_appiconset(source: Path, target_dir: Path) -> Path:
    image = load_source(source)
    iconset = target_dir / "Assets.xcassets" / "AppIcon.appiconset"
    images = []
    for name, size, idiom, point, scale in IOS_ICONS:
        # The marketing icon must be fully opaque or App Store Connect rejects it.
        art = _scaled(image, size)
        if idiom == "ios-marketing":
            flat = Image.new("RGBA", art.size, (255, 255, 255, 255))
            flat.alpha_composite(art)
            art = flat
        _write(art, iconset / name)
        images.append({"filename": name, "idiom": idiom, "size": point, "scale": scale})

    (iconset / "Contents.json").write_text(
        json.dumps({"images": images, "info": {"author": "native-mirror", "version": 1}}, indent=2)
        + "\n",
        encoding="utf-8",
    )
    (target_dir / "Assets.xcassets" / "Contents.json").write_text(
        json.dumps({"info": {"author": "native-mirror", "version": 1}}, indent=2) + "\n",
        encoding="utf-8",
    )
    return iconset


# --- the fallback icon -------------------------------------------------------------------------


def write_default_icon(target: Path, *, size: int = 1024) -> Path:
    """A placeholder so a bare-URL build works before anyone has drawn an icon.

    A rounded dark tile with a light pane and its reflection — enough to tell two mirrors
    apart on a taskbar, and obviously a placeholder.
    """
    image = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    pad = size // 16
    draw.rounded_rectangle(
        (pad, pad, size - pad, size - pad),
        radius=int(size * 0.22),
        fill=(16, 16, 20, 255),
    )

    centre = size // 2
    width = int(size * 0.30)
    height = int(size * 0.34)
    gap = int(size * 0.035)

    draw.rounded_rectangle(
        (centre - width // 2, centre - height - gap // 2, centre + width // 2, centre - gap // 2),
        radius=int(size * 0.035),
        fill=(236, 238, 245, 255),
    )
    # The reflection: same pane, dimmer, below the seam.
    draw.rounded_rectangle(
        (centre - width // 2, centre + gap // 2, centre + width // 2, centre + height + gap // 2),
        radius=int(size * 0.035),
        fill=(236, 238, 245, 70),
    )

    target.parent.mkdir(parents=True, exist_ok=True)
    image.save(target, format="PNG")
    return target


# --- the generated tree under static/icons ------------------------------------------------------


def _newest(folder: Path) -> float:
    return max((item.stat().st_mtime for item in folder.rglob("*") if item.is_file()), default=0.0)


def is_stale(source: Path, folder: Path) -> bool:
    """True when the icons need regenerating because icon.png is newer than they are."""
    return not folder.is_dir() or source.stat().st_mtime > _newest(folder)


def generate(platform_id: str, source: Path, folder: Path, *, background: str, app_id: str) -> None:
    """Write one platform's icons into `folder`, in the layout that platform's build wants."""
    if platform_id == "windows":
        windows_ico(source, folder / "app.ico")
    elif platform_id == "android":
        android_icons(source, folder / "res", background=background)
    elif platform_id == "linux":
        linux_icons(source, folder, app_id)
    elif platform_id == "macos":
        macos_iconset(source, folder)
    elif platform_id == "ios":
        ios_appiconset(source, folder)
    else:
        raise die(f"no icon layout defined for platform {platform_id!r}")


def ensure(platform_id: str, source: Path, *, background: str, app_id: str,
           force: bool = False, quiet: bool = True) -> Path:
    """The icon directory for a platform, generating it if missing or out of date.

    Builds call this rather than demanding that `setup` was run first, so a fresh clone
    with a replaced icon.png never fails for want of a step.
    """
    if not source.is_file():
        raise die(f"no icon to work from: {source}")
    folder = icons_dir(platform_id)
    if force or is_stale(source, folder):
        shutil.rmtree(folder, ignore_errors=True)
        folder.mkdir(parents=True, exist_ok=True)
        generate(platform_id, source, folder, background=background, app_id=app_id)
        if not quiet:
            echo(f"  {platform_id:<8} {folder}")
    elif not quiet:
        echo(f"  {platform_id:<8} up to date")
    return folder


def copy_tree(source: Path, target: Path) -> None:
    """Merge a generated icon tree into a build directory, leaving what is already there."""
    for item in source.rglob("*"):
        if item.is_file():
            destination = target / item.relative_to(source)
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(item, destination)
