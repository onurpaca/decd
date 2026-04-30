"""CLI subcommands: `decd run`, `validate`, `list-actions`, `list-widgets`,
`list-sources`. Run is the default — bare `decd` is equivalent to `decd run`.

`validate` walks the config, reports problems with non-zero exit on issues:

- icon files that don't resolve under `config_dir/`, the bundled assets,
  or as absolute paths
- action types that aren't in the registry
- bind references to undefined sources
- widget types that aren't registered
- key positions outside the 4×2 grid
- malformed dial indices
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

from decd.actions import registered_actions
from decd.bindings import parse_bind
from decd.config import Config, resolve_icon
from decd.device import supported_devices
from decd.sources import _SOURCE_REGISTRY
from decd.widgets import registered_widgets


def cmd_validate(path: str | None) -> int:
    try:
        config = Config.load(Path(path) if path else None)
    except FileNotFoundError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    issues: list[str] = []
    actions = set(registered_actions())
    widgets = set(registered_widgets())
    source_types = set(_SOURCE_REGISTRY)
    config_dir = config.config_dir

    # Sources
    source_names: set[str] = set()
    for s in config.sources():
        name = s.get("name") or s.get("type") or "?"
        source_names.add(str(name))
        stype = s.get("type")
        if not stype:
            issues.append(f"source {name!r}: missing `type:`")
            continue
        if stype not in source_types:
            issues.append(f"source {name!r}: unknown type {stype!r} (available: {sorted(source_types)})")
        if not s.get("url"):
            issues.append(f"source {name!r}: missing `url:`")

    # Pages: keys + dials
    for pi, page in enumerate(config.pages()):
        page_name = page.get("name") or page.get("id") or f"#{pi}"
        for ki, key in enumerate(page.get("keys") or []):
            ctx = f"page {page_name!r} key #{ki}"
            pos = key.get("position")
            if not (isinstance(pos, list) and len(pos) == 2):
                issues.append(f"{ctx}: bad position {pos!r}")
            else:
                x, y = int(pos[0]), int(pos[1])
                if not (0 <= x <= 3 and 0 <= y <= 1):
                    issues.append(f"{ctx}: position {pos} outside 4x2 grid")
            icon = key.get("icon")
            if icon and resolve_icon(icon, config_dir) is None:
                issues.append(f"{ctx}: icon {icon!r} cannot be resolved")
            for ai, a in enumerate(key.get("actions") or []):
                t = a.get("type") if isinstance(a, dict) else None
                if t and t not in actions:
                    issues.append(f"{ctx} action #{ai}: unknown type {t!r}")
            for ai, a in enumerate(key.get("hold") or []):
                t = a.get("type") if isinstance(a, dict) else None
                if t and t not in actions:
                    issues.append(f"{ctx} hold action #{ai}: unknown type {t!r}")
            bind = parse_bind(key.get("bind"))
            if bind is not None and bind.source not in source_names:
                issues.append(f"{ctx}: bind references undefined source {bind.source!r}")
            widget = key.get("widget")
            if isinstance(widget, dict):
                wt = widget.get("type")
                if wt and wt not in widgets:
                    issues.append(f"{ctx}: unknown widget type {wt!r} (available: {sorted(widgets)})")

        for di, dial in enumerate(page.get("dials") or []):
            ctx = f"page {page_name!r} dial #{di}"
            idx = dial.get("index")
            if not isinstance(idx, int) or not (0 <= idx <= 3):
                issues.append(f"{ctx}: index must be 0..3, got {idx!r}")
            for ai, a in enumerate((dial.get("actions") or [])
                                   + (dial.get("rotate_cw") or [])
                                   + (dial.get("rotate_ccw") or [])):
                t = a.get("type") if isinstance(a, dict) else None
                if t and t not in actions:
                    issues.append(f"{ctx} action #{ai}: unknown type {t!r}")
            bind = parse_bind(dial.get("bind"))
            if bind is not None and bind.source not in source_names:
                issues.append(f"{ctx}: bind references undefined source {bind.source!r}")

    # Triggers
    for ti, t in enumerate(config.triggers()):
        ctx = f"trigger #{ti}"
        if t.get("source") not in source_names:
            issues.append(f"{ctx}: source {t.get('source')!r} not configured")
        if not t.get("event") and not t.get("match"):
            issues.append(f"{ctx}: must declare either `event:` (HA) or `match:` (generic ws)")
        for ai, a in enumerate(t.get("actions") or []):
            at = a.get("type") if isinstance(a, dict) else None
            if at and at not in actions:
                issues.append(f"{ctx} action #{ai}: unknown type {at!r}")

    if issues:
        for line in issues:
            print(f"  {line}")
        print(f"\n{len(issues)} issue(s) found.")
        return 1
    print("config OK")
    return 0


def cmd_list_actions() -> int:
    for a in registered_actions():
        print(a)
    return 0


def cmd_list_widgets() -> int:
    for w in registered_widgets():
        print(w)
    return 0


def cmd_list_sources() -> int:
    for s in sorted(_SOURCE_REGISTRY):
        print(s)
    return 0


def cmd_list_devices() -> int:
    for cls in supported_devices():
        caps = cls.CAPABILITIES
        pids = ", ".join(f"0x{p:04x}" for p in cls.PIDS)
        bits = [f"{caps.rows}x{caps.cols} keys"]
        if caps.has_dials:
            bits.append(f"{caps.dials} dials")
        if caps.has_touchscreen:
            tw, th = caps.touchscreen
            bits.append(f"{tw}x{th} touchscreen")
        print(f"{cls.NAME}  [VID 0x{cls.VID:04x}, PID {pids}]  {' + '.join(bits)}")
    return 0


def cmd_run() -> int:
    import asyncio
    from decd.daemon import main as _async_main
    asyncio.run(_async_main())
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="decd",
        description="Linux daemon for Elgato Stream Deck devices.",
    )
    sub = p.add_subparsers(dest="cmd")
    sub.add_parser("run", help="run the daemon (default)")
    pv = sub.add_parser("validate", help="check config for problems")
    pv.add_argument("path", nargs="?", help="config path (default: ~/.config/decd/config.yaml)")
    sub.add_parser("list-actions", help="print registered action types")
    sub.add_parser("list-widgets", help="print registered widget types")
    sub.add_parser("list-sources", help="print registered source types")
    sub.add_parser("list-devices", help="print supported hardware devices")
    return p


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()
    cmd = args.cmd or "run"
    if cmd == "run":
        sys.exit(cmd_run())
    if cmd == "validate":
        sys.exit(cmd_validate(args.path))
    if cmd == "list-actions":
        sys.exit(cmd_list_actions())
    if cmd == "list-widgets":
        sys.exit(cmd_list_widgets())
    if cmd == "list-sources":
        sys.exit(cmd_list_sources())
    if cmd == "list-devices":
        sys.exit(cmd_list_devices())
    parser.error(f"unknown command: {cmd}")


if __name__ == "__main__":
    main()
