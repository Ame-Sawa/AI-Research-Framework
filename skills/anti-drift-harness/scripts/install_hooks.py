#!/usr/bin/env python3
"""Idempotent installer / uninstaller / status inspector for anti-drift-harness L1 hooks & deterministic guardrails.

Manages:
- <config_dir>/hooks/drift_guard.py (copied from this Skill's scripts/drift_guard.py)
- <config_dir>/hooks/guardrails.py (copied from this Skill's scripts/guardrails.py)
- Top-level `"anti-drift-harness"` and `"harness-guardrails"` entries inside <config_dir>/hooks.json

Preserves all other hook groups in hooks.json and creates hooks.json.bak before writing.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
from pathlib import Path
from typing import Any

SKILL_SCRIPTS_DIR = Path(__file__).resolve().parent
SOURCE_SCRIPT = SKILL_SCRIPTS_DIR / "drift_guard.py"
GUARDRAILS_SOURCE_SCRIPT = SKILL_SCRIPTS_DIR / "guardrails.py"
HOOK_GROUP_KEY = "anti-drift-harness"
GUARDRAILS_GROUP_KEY = "harness-guardrails"

EDIT_MATCHER = "edit_file|write_file|replace_file_content|multi_replace_file_content|write_to_file"
POST_MATCHER = f"read_file|run_command|{EDIT_MATCHER}|invoke_subagent"
GUARDRAILS_MATCHER = f"run_command|manage_task|{EDIT_MATCHER}"


def build_guardrails_group() -> dict[str, Any]:
    return {
        "PreToolUse": [
            {
                "matcher": GUARDRAILS_MATCHER,
                "hooks": [
                    {
                        "type": "command",
                        "command": "python -X utf8 hooks/guardrails.py",
                        "timeout": 5,
                    }
                ],
            }
        ]
    }


def build_hook_group() -> dict[str, Any]:
    return {
        "PreToolUse": [
            {
                "matcher": EDIT_MATCHER,
                "hooks": [
                    {
                        "type": "command",
                        "command": "python -X utf8 hooks/drift_guard.py PreToolUse",
                        "timeout": 5,
                    }
                ],
            }
        ],
        "PreInvocation": [
            {
                "type": "command",
                "command": "python -X utf8 hooks/drift_guard.py PreInvocation",
                "timeout": 5,
            }
        ],
        "PostToolUse": [
            {
                "matcher": POST_MATCHER,
                "hooks": [
                    {
                        "type": "command",
                        "command": "python -X utf8 hooks/drift_guard.py PostToolUse",
                        "timeout": 5,
                    }
                ],
            }
        ],
    }


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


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


def do_install(config_dir: Path) -> int:
    if not SOURCE_SCRIPT.is_file():
        sys.stderr.write(f"[ERROR] Source script missing: {SOURCE_SCRIPT}\n")
        return 1
    if not GUARDRAILS_SOURCE_SCRIPT.is_file():
        sys.stderr.write(f"[ERROR] Guardrails source script missing: {GUARDRAILS_SOURCE_SCRIPT}\n")
        return 1

    hooks_dir = config_dir / "hooks"
    hooks_dir.mkdir(parents=True, exist_ok=True)
    target_script = hooks_dir / "drift_guard.py"
    target_guardrails = hooks_dir / "guardrails.py"
    shutil.copy2(SOURCE_SCRIPT, target_script)
    shutil.copy2(GUARDRAILS_SOURCE_SCRIPT, target_guardrails)

    hooks_json_path = config_dir / "hooks.json"
    data = _load_hooks_json(hooks_json_path)
    data[GUARDRAILS_GROUP_KEY] = build_guardrails_group()
    data[HOOK_GROUP_KEY] = build_hook_group()
    _save_hooks_json(hooks_json_path, data)

    print(f"[OK] Installed drift_guard.py -> {target_script}")
    print(f"[OK] Installed guardrails.py -> {target_guardrails}")
    print(f"[OK] Registered `{GUARDRAILS_GROUP_KEY}` & `{HOOK_GROUP_KEY}` in {hooks_json_path}")
    return 0


def do_uninstall(config_dir: Path) -> int:
    hooks_json_path = config_dir / "hooks.json"
    removed_entry = False
    if hooks_json_path.is_file():
        data = _load_hooks_json(hooks_json_path)
        changed = False
        for key in (HOOK_GROUP_KEY, GUARDRAILS_GROUP_KEY):
            if key in data:
                del data[key]
                changed = True
        if changed:
            _save_hooks_json(hooks_json_path, data)
            removed_entry = True

    removed_script = False
    for name in ("drift_guard.py", "guardrails.py"):
        p = config_dir / "hooks" / name
        if p.is_file():
            p.unlink()
            removed_script = True

    print(f"[OK] Uninstall complete (entry_removed={removed_entry}, script_removed={removed_script})")
    return 0


def do_status(config_dir: Path) -> int:
    hooks_json_path = config_dir / "hooks.json"
    target_script = config_dir / "hooks" / "drift_guard.py"
    target_guardrails = config_dir / "hooks" / "guardrails.py"

    script_exists = target_script.is_file()
    hash_match = script_exists and SOURCE_SCRIPT.is_file() and (_sha256(target_script) == _sha256(SOURCE_SCRIPT))
    guardrails_exists = target_guardrails.is_file()
    guardrails_hash_match = (
        guardrails_exists
        and GUARDRAILS_SOURCE_SCRIPT.is_file()
        and (_sha256(target_guardrails) == _sha256(GUARDRAILS_SOURCE_SCRIPT))
    )
    registered = False
    guardrails_registered = False
    if hooks_json_path.is_file():
        try:
            data = _load_hooks_json(hooks_json_path)
            registered = HOOK_GROUP_KEY in data
            guardrails_registered = GUARDRAILS_GROUP_KEY in data
        except Exception:
            registered = False
            guardrails_registered = False

    status = {
        "config_dir": str(config_dir),
        "script_installed": script_exists,
        "script_matches_skill_source": hash_match,
        "hooks_json_registered": registered,
        "source_sha256": _sha256(SOURCE_SCRIPT)[:12] if SOURCE_SCRIPT.is_file() else None,
        "installed_sha256": _sha256(target_script)[:12] if script_exists else None,
        "guardrails_installed": guardrails_exists,
        "guardrails_matches_skill_source": guardrails_hash_match,
        "guardrails_registered": guardrails_registered,
        "guardrails_source_sha256": _sha256(GUARDRAILS_SOURCE_SCRIPT)[:12] if GUARDRAILS_SOURCE_SCRIPT.is_file() else None,
        "guardrails_installed_sha256": _sha256(target_guardrails)[:12] if guardrails_exists else None,
    }
    print(json.dumps(status, ensure_ascii=False, indent=2))
    all_ok = script_exists and hash_match and registered and guardrails_exists and guardrails_hash_match and guardrails_registered
    return 0 if all_ok else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Install, uninstall, or inspect anti-drift-harness L1 hooks.")
    parser.add_argument("action", choices=("install", "uninstall", "status"))
    parser.add_argument(
        "--config-dir",
        default=str(Path("~/.gemini/config").expanduser()),
        help="Target Antigravity config directory (default: ~/.gemini/config)",
    )
    args = parser.parse_args(argv)
    config_dir = Path(args.config_dir).expanduser().resolve()

    if args.action == "install":
        return do_install(config_dir)
    if args.action == "uninstall":
        return do_uninstall(config_dir)
    return do_status(config_dir)


if __name__ == "__main__":
    raise SystemExit(main())
