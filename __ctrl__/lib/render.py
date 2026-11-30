"""{{placeholder}} substitution, so every client's config is a readable template in git.

Not a template engine on purpose: loops and conditionals belong in the Python that
prepares the values, where they can be tested, not in a text file.
"""

from __future__ import annotations

import re
from pathlib import Path

TOKEN = re.compile(r"\{\{\s*([a-zA-Z0-9_]+)\s*\}\}")


def render(text: str, values: dict[str, object]) -> str:
    """Replace every {{name}} with values[name]. An unknown name is an error, not a blank."""
    missing: list[str] = []

    def swap(match: re.Match[str]) -> str:
        name = match.group(1)
        if name not in values:
            missing.append(name)
            return match.group(0)
        return str(values[name])

    out = TOKEN.sub(swap, text)
    if missing:
        raise SystemExit(
            "error: template asked for value(s) nothing provided: " + ", ".join(sorted(set(missing)))
        )
    return out


def render_file(template: Path, target: Path, values: dict[str, object]) -> Path:
    if not template.is_file():
        raise SystemExit(f"error: template not found: {template}")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(render(template.read_text(encoding="utf-8"), values), encoding="utf-8")
    return target


def c_string(value: str) -> str:
    """A Python string as a C string literal body (no surrounding quotes)."""
    return (
        value.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\n", "\\n")
        .replace("\r", "")
        .replace("\t", "\\t")
    )


def xml_text(value: str) -> str:
    return (
        value.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )
