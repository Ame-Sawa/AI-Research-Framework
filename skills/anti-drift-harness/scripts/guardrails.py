#!/usr/bin/env python3
"""Deterministic PreToolUse guardrails hook for Antigravity (~/.gemini/config/hooks.json).

Enforces 6 mechanical invariants so they do not suffer p^N prompt compliance decay:
1. run_command: auto-inject NotificationTimeoutSeconds=60 via `overwrite` when omitted (non-daemon).
2. run_command: deny PowerShell double-quoted `$VAR` expansion inside `ssh` commands.
3. run_command: deny bare `git grep` without `--untracked` (silently misses untracked files).
4. edit/write: protect read-only `kb/raw/` and `kb/baseline/` from edits or overwriting existing files.
5. write_file: deny single-call writes exceeding 12 KB or 320 lines (prevent stream truncation).
6. manage_task: deny high-frequency busy-polling (`Action=status` on the same TaskId > 2 times in 45s).

Fail-open on unexpected exceptions so hook bugs never brick the agent loop.
"""

from __future__ import annotations

import json
import os
import re
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

MAX_WRITE_BYTES = 12 * 1024
MAX_WRITE_LINES = 320
DEFAULT_TIMEOUT_SECONDS = 60
MANAGE_TASK_POLL_WINDOW_SECONDS = 45.0
MANAGE_TASK_POLL_MAX_CALLS = 2
POLL_STATE_FILE = Path.home() / ".gemini" / "config" / "guardrails_state" / "manage_task_poll.json"

EDIT_TOOLS = {
    "edit_file",
    "replace_file_content",
    "multi_replace_file_content",
}
WRITE_TOOLS = {
    "write_file",
    "write_to_file",
}

RE_BARE_GIT_GREP = re.compile(r"\bgit\s+grep\b", re.IGNORECASE)
RE_SSH_CMD = re.compile(r"\bssh\b", re.IGNORECASE)
RE_DOUBLE_QUOTED = re.compile(r'"([^"]*)"')
RE_UNESCAPED_PS_VAR = re.compile(r"(?<!`)\$[A-Za-z_][A-Za-z0-9_]*")
RE_READONLY_KB = re.compile(r"(?:^|/)kb/(?:raw|baseline)/", re.IGNORECASE)


def _extract_path(args: dict[str, Any]) -> str | None:
    for key in ("Path", "TargetFile", "path", "file_path", "FilePath"):
        val = args.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return None


def _normalize_posix(raw_path: str) -> str:
    return raw_path.replace("\\", "/")


def _has_ps_ssh_var_trap(cmd: str) -> bool:
    m = RE_SSH_CMD.search(cmd)
    if not m:
        return False
    tail = cmd[m.end():]
    for quoted in RE_DOUBLE_QUOTED.findall(tail):
        if RE_UNESCAPED_PS_VAR.search(quoted):
            return True
    return False


def _poll_state_path() -> Path:
    override = os.environ.get("GUARDRAILS_POLL_STATE_FILE")
    if override and override.strip():
        return Path(override.strip())
    return POLL_STATE_FILE


def _load_poll_state(path: Path) -> dict[str, list[float]]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
        if isinstance(raw, dict):
            cleaned: dict[str, list[float]] = {}
            for k, v in raw.items():
                if isinstance(k, str) and isinstance(v, list):
                    cleaned[k] = [float(x) for x in v if isinstance(x, (int, float))]
            return cleaned
    except Exception:
        pass
    return {}


def _save_poll_state(path: Path, state: dict[str, list[float]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        dir=path.parent, delete=False, mode="w", encoding="utf-8", newline="\n"
    ) as tmp:
        tmp_path = Path(tmp.name)
        try:
            json.dump(state, tmp, ensure_ascii=False)
            tmp.close()
            tmp_path.replace(path)
        finally:
            tmp.close()
            tmp_path.unlink(missing_ok=True)


def _check_manage_task_poll_limit(
    payload: dict[str, Any], task_id: str, now: float | None = None
) -> dict[str, Any]:
    ts = time.time() if now is None else now
    conv_id = str(payload.get("conversationId") or payload.get("sessionId") or "").strip()
    key = f"{conv_id}::{task_id}" if conv_id else task_id

    state_path = _poll_state_path()
    state = _load_poll_state(state_path)
    cutoff = ts - MANAGE_TASK_POLL_WINDOW_SECONDS

    # Prune stale entries across all keys so state stays tiny
    pruned: dict[str, list[float]] = {}
    for k, timestamps in state.items():
        recent = [t for t in timestamps if t >= cutoff]
        if recent:
            pruned[k] = recent

    recent_for_task = pruned.get(key, [])
    if len(recent_for_task) >= MANAGE_TASK_POLL_MAX_CALLS:
        _save_poll_state(state_path, pruned)
        return {
            "decision": "deny",
            "reason": (
                f"[Harness Guardrail] 检测到在 {int(MANAGE_TASK_POLL_WINDOW_SECONDS)} 秒内对同一后台任务"
                f"（`{task_id}`）连续调用 `manage_task(status)` 超过 {MANAGE_TASK_POLL_MAX_CALLS} 次（忙等轮询熔断）。"
                "严禁继续轮询！若已挂载 `schedule` 定时器，请立即**不调用任何工具**直接结束当前 turn 等待系统异步唤醒；"
                "若尚未挂载定时器且需继续等待，请仅调用一次 `schedule(DurationSeconds=60, TimerCondition=\"any\")` 后立刻结束 turn。"
            ),
        }

    recent_for_task.append(ts)
    pruned[key] = recent_for_task
    _save_poll_state(state_path, pruned)
    return {"decision": "allow"}


def evaluate_pre_tool_use(payload: dict[str, Any], now: float | None = None) -> dict[str, Any]:
    tool_call = payload.get("toolCall")
    if not isinstance(tool_call, dict):
        return {"decision": "allow"}

    tool_name = str(tool_call.get("name") or "").strip()
    args = tool_call.get("args")
    if not isinstance(args, dict):
        args = {}

    # --- Rule 6: Anti-busy-polling circuit breaker for manage_task(status) ---
    if tool_name == "manage_task":
        action = str(args.get("Action") or args.get("action") or "").strip().lower()
        task_id = str(args.get("TaskId") or args.get("taskId") or "").strip()
        if action == "status" and task_id:
            return _check_manage_task_poll_limit(payload, task_id, now=now)
        return {"decision": "allow"}

    # --- Guardrails for run_command ---
    if tool_name == "run_command":
        cmd = str(args.get("CommandLine") or "")

        # Rule 2: PowerShell -> SSH double-quoted $VAR trap
        if _has_ps_ssh_var_trap(cmd):
            return {
                "decision": "deny",
                "reason": (
                    "[Harness Guardrail] 检测到 ssh 命令在 PowerShell 双引号内使用了未转义的 `$VAR`，"
                    "PowerShell 会在本地将其展开为空。请改用单引号 `'...'` 包裹远端命令，或显式写死完整 PATH。"
                ),
            }

        # Rule 3: Ban bare `git grep`
        if RE_BARE_GIT_GREP.search(cmd) and "--untracked" not in cmd:
            return {
                "decision": "deny",
                "reason": (
                    "[Harness Guardrail] 禁止使用裸 `git grep`（会静默漏检未 git add 的新文件）。"
                    "请改用 `rg`（ripgrep）或显式加上 `--untracked`。"
                ),
            }

        # Rule 1: Auto-inject NotificationTimeoutSeconds when omitted on non-daemon commands
        is_daemon = bool(args.get("IsDaemon", False))
        timeout_val = args.get("NotificationTimeoutSeconds")
        if not is_daemon and (timeout_val is None or timeout_val == 0):
            return {
                "decision": "allow",
                "overwrite": {
                    "NotificationTimeoutSeconds": DEFAULT_TIMEOUT_SECONDS,
                },
            }

        return {"decision": "allow"}

    # --- Guardrails for file edits & writes ---
    if tool_name in EDIT_TOOLS or tool_name in WRITE_TOOLS:
        raw_path = _extract_path(args)
        if raw_path:
            norm = _normalize_posix(raw_path)
            if RE_READONLY_KB.search(norm):
                if tool_name in EDIT_TOOLS:
                    return {
                        "decision": "deny",
                        "reason": (
                            f"[Harness Guardrail] `{norm}` 位于只读知识库区（kb/raw/ 或 kb/baseline/），"
                            "严禁修改已有原件。如需新增版本或勘误，请以新路径写入新文件。"
                        ),
                    }
                # For write_file: allow creating a brand-new file, block modifying an existing file
                target = Path(raw_path)
                if not target.is_absolute():
                    cwd = payload.get("cwd")
                    if isinstance(cwd, str) and cwd.strip():
                        target = Path(cwd) / target
                if target.exists():
                    return {
                        "decision": "deny",
                        "reason": (
                            f"[Harness Guardrail] `{norm}` 为只读区（kb/raw/ 或 kb/baseline/）中已存在的文件，"
                            "严禁覆盖或追加修改。请以新文件名写入或修改 wiki/ 专题页。"
                        ),
                    }

    # --- Rule 5: Single write_file size guardrail ---
    if tool_name in WRITE_TOOLS:
        content = args.get("Content")
        if content is None:
            content = args.get("CodeContent")
        if isinstance(content, str):
            byte_len = len(content.encode("utf-8"))
            line_count = content.count("\n") + (1 if content else 0)
            if byte_len > MAX_WRITE_BYTES or line_count > MAX_WRITE_LINES:
                return {
                    "decision": "deny",
                    "reason": (
                        f"[Harness Guardrail] 单次写入体积过大（{byte_len} B / {line_count} 行，"
                        f"超出 {MAX_WRITE_BYTES} B / {MAX_WRITE_LINES} 行上限），易触发流式中断。"
                        "请先写入首段（≤ 10 KB），后续轮次使用 write_file(Append=true) 分段续写。"
                    ),
                }

    return {"decision": "allow"}


def main() -> None:
    try:
        raw = sys.stdin.read()
        payload = json.loads(raw) if raw.strip() else {}
        if not isinstance(payload, dict):
            payload = {}
        event_name = str(payload.get("hookEventName") or "")
        if event_name == "PreToolUse":
            result = evaluate_pre_tool_use(payload)
        else:
            result = {"decision": "allow"}
    except Exception:
        result = {"decision": "allow"}

    sys.stdout.write(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
