#!/usr/bin/env python3
"""Manage Antigravity hooks while preserving unrelated groups."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
from pathlib import Path
from typing import Any

EDIT_MATCHER = "edit_file|write_file|replace_file_content|multi_replace_file_content|write_to_file"
POST_MATCHER = f"read_file|run_command|{EDIT_MATCHER}|invoke_subagent"
GUARDRAILS_MATCHER = f"run_command|manage_task|{EDIT_MATCHER}"
PYTHON = "python" if os.name == "nt" else "python3"
SYNC = "cross-session-sync"


def command(script, matcher=None):
    hook = {"type": "command", "command": f"{PYTHON} -X utf8 hooks/{script}", "timeout": 5}
    return [hook] if matcher is None else [{"matcher": matcher, "hooks": [hook]}]


GROUPS = {
    "harness-guardrails": ("guardrails", {
        "PreToolUse": command("guardrails.py", GUARDRAILS_MATCHER),
    }),
    "anti-drift-harness": ("drift_guard", {
        "PreToolUse": command("drift_guard.py PreToolUse", EDIT_MATCHER),
        "PreInvocation": command("drift_guard.py PreInvocation"),
        "PostToolUse": command("drift_guard.py PostToolUse", POST_MATCHER),
    }),
    SYNC: ("session_sync", {
        "SessionStart": command("session_sync.py"),
        "PostToolUse": command("session_sync.py", EDIT_MATCHER),
        "PreInvocation": command("session_sync.py"),
    }),
}


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else ""


def _load_hooks_json(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict):
        raise ValueError(f"{path} must contain a JSON object at top level")
    return data


def _save_hooks_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_file():
        backup = path.with_suffix(".json.bak")
        shutil.copy2(path, backup)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("install", "uninstall", "status"))
    parser.add_argument("--config-dir", default="~/.gemini/config")
    parser.add_argument("--no-session-sync", action="store_true", help="Leave cross-session sync unmanaged")
    args = parser.parse_args(argv)
    root = Path(args.config_dir).expanduser().resolve()
    path = root / "hooks.json"
    try:
        data = _load_hooks_json(path)
    except (ValueError, OSError):
        if args.action != "status":
            raise
        data = {}

    status = {"config_dir": str(root)}
    ok = True
    changed = False
    for key, (name, group) in GROUPS.items():
        source = Path(__file__).resolve().with_name(name + ".py")
        target = root / "hooks" / source.name
        enabled = key != SYNC or not args.no_session_sync
        if args.action == "status":
            original, installed = _sha256(source), _sha256(target)
            matches = bool(installed) and original == installed
            registered = data.get(key) == group
            # Keep the original drift_guard field names.
            prefix = "" if name == "drift_guard" else name + "_"
            script = prefix or "script_"
            status[script + "installed"] = bool(installed)
            status[script + "matches_skill_source"] = matches
            status[(prefix or "hooks_json_") + "registered"] = registered
            status[prefix + "source_sha256"] = original[:12] or None
            status[prefix + "installed_sha256"] = installed[:12] or None
            if enabled and not (matches and registered):
                ok = False
        elif enabled and args.action == "install":
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
            data[key] = group
            changed = True
            print(f"[OK] Installed {key} -> {target}")
        elif enabled:
            if key in data:
                del data[key]
                changed = True
            if target.is_file():
                target.unlink()

    if changed:
        _save_hooks_json(path, data)
    if args.action == "status":
        print(json.dumps(status, ensure_ascii=False, indent=2))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
