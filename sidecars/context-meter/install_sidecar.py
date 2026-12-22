#!/usr/bin/env python3
"""Install the Antigravity Context Meter sidecar and register it in config.json."""
from __future__ import annotations

import argparse
import importlib.util
import json
import shutil
import uuid
from pathlib import Path
from typing import Any

SIDECAR_NAME = "context-meter"
RUNTIME_FILES = (
    "codex_usage.mjs",
    "codex_usage.py",
    "index.html",
    "main.mjs",
    "overlay.py",
    "overlay_core.py",
    "package.json",
    "sidecar.json",
    "Start-Context-Overlay.vbs",
    "win_dock.py",
)


def _load_json(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict):
        raise ValueError(f"{path} must contain a JSON object at top level")
    return data


def _resolve_node_command(explicit: str) -> str:
    if explicit:
        return explicit
    return shutil.which("node") or "node"


def install(config_dir: Path, node_cmd: str = "", skip_enable: bool = False) -> None:
    src_dir = Path(__file__).resolve().parent
    dest_dir = config_dir / "sidecars" / SIDECAR_NAME
    dest_dir.mkdir(parents=True, exist_ok=True)

    for name in RUNTIME_FILES:
        src = src_dir / name
        if not src.is_file():
            raise FileNotFoundError(f"Missing sidecar source file: {src}")
        shutil.copy2(src, dest_dir / name)

    manifest_path = dest_dir / "sidecar.json"
    manifest = _load_json(manifest_path)
    resolved_node = _resolve_node_command(node_cmd)
    manifest["command"] = resolved_node
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"[OK] Installed {SIDECAR_NAME} -> {dest_dir} (node: {resolved_node})")

    if not skip_enable:
        cfg_path = config_dir / "config.json"
        cfg = _load_json(cfg_path)
        sidecars = cfg.setdefault("sidecars", {})
        if not isinstance(sidecars, dict):
            raise ValueError(f"{cfg_path} 'sidecars' field must be a JSON object")
        entry = sidecars.get(SIDECAR_NAME)
        if not isinstance(entry, dict):
            entry = {
                "enabled": True,
                "projectId": str(uuid.uuid4()),
                "resolvedPermissions": {},
                "schemaVersion": 1,
            }
            sidecars[SIDECAR_NAME] = entry
        else:
            entry["enabled"] = True
            entry.setdefault("projectId", str(uuid.uuid4()))
            entry.setdefault("resolvedPermissions", {})
            entry.setdefault("schemaVersion", 1)

        if cfg_path.is_file():
            shutil.copy2(cfg_path, cfg_path.with_suffix(".json.bak"))
        cfg_path.write_text(
            json.dumps(cfg, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        print(f"[OK] Enabled {SIDECAR_NAME} in {cfg_path}")

    sdk_candidates = (
        config_dir / "node_modules" / "sidecar_sdk" / "index.mjs",
        Path.home() / ".gemini" / "antigravity" / "lib" / "node_modules" / "sidecar_sdk" / "index.mjs",
    )
    if not any(p.is_file() for p in sdk_candidates):
        print(
            "[WARN] sidecar_sdk not found yet. Launch Antigravity at least once so its "
            "built-in sidecar_sdk is unpacked."
        )
    if resolved_node == "node":
        print("[WARN] 'node' was not found on PATH; install Node.js 18+ before starting Antigravity.")
    if importlib.util.find_spec("PySide6") is None:
        print(
            "[INFO] PySide6 is not installed. The Antigravity auxiliary pane Web UI works "
            "without it; run `pip install PySide6` if you want the desktop floating overlay."
        )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config-dir", default="~/.gemini/config")
    parser.add_argument("--node", default="", help="Override node executable written into sidecar.json")
    parser.add_argument("--no-enable", action="store_true", help="Copy sidecar files without editing config.json")
    args = parser.parse_args(argv)
    install(Path(args.config_dir).expanduser().resolve(), node_cmd=args.node, skip_enable=args.no_enable)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
