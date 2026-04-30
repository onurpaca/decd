"""YAML config loader with validation."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

import yaml


DEFAULT_CONFIG_PATHS = [
    Path("~/.config/decd/config.yaml").expanduser(),
    Path("/etc/decd/config.yaml"),
]


def _find_config() -> Path | None:
    for path in DEFAULT_CONFIG_PATHS:
        if path.exists():
            return path
    return None


def resolve_icon(icon_path: str, config_dir: Path) -> Path | None:
    """Resolve icon path relative to config or absolute."""
    p = Path(icon_path)
    if p.is_absolute():
        return p if p.exists() else None
    resolved = config_dir / icon_path
    if resolved.exists():
        return resolved
    bundled_assets = Path(__file__).parent / "assets"
    # Allow referring to bundled icons as either "icons/foo.png" or "foo.png"
    for candidate in (bundled_assets / p, bundled_assets / "icons" / p):
        if candidate.exists():
            return candidate
    return None


class Config:
    """Decd configuration."""

    def __init__(self, data: dict[str, Any], config_dir: Path) -> None:
        self._data = data
        self.config_dir = config_dir

    @classmethod
    def load(cls, path: str | Path | None = None) -> Config:
        if path is None:
            path = _find_config()
        if path is None:
            raise FileNotFoundError("No config file found")
        path = Path(path)
        config_dir = path.parent
        with open(path) as f:
            data = yaml.safe_load(f)
        return cls(data, config_dir)

    def device_id(self) -> str:
        return self._data.get("device", {}).get("id", "unknown")

    def sources(self) -> list[dict[str, Any]]:
        """Return external WebSocket source specs.

        Reads top-level `sources:` list. As a backward-compatible shortcut,
        a top-level `ha:` block is translated into a single
        `home_assistant`-typed source named `ha`.
        """
        specs = self._data.get("sources")
        if isinstance(specs, list) and specs:
            return [s for s in specs if isinstance(s, dict)]
        ha = self._data.get("ha")
        if isinstance(ha, dict) and ha.get("url"):
            return [{
                "name": "ha",
                "type": "home_assistant",
                "url": ha["url"],
                "token_env": ha.get("token_env", "HA_TOKEN"),
            }]
        return []

    def pages(self) -> list[dict[str, Any]]:
        return self._data.get("pages", [])

    def triggers(self) -> list[dict[str, Any]]:
        items = self._data.get("triggers")
        if isinstance(items, list):
            return [t for t in items if isinstance(t, dict)]
        return []

    def brightness(self) -> int:
        return self._data.get("device", {}).get("brightness", 100)
