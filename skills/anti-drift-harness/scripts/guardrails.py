#!/usr/bin/env python3
"""Deterministic PreToolUse guardrails hook for Antigravity (~/.gemini/config/hooks.json).

Enforces 8 mechanical invariants so they do not suffer p^N prompt compliance decay:
1. run_command: auto-inject NotificationTimeoutSeconds=60 via `overwrite` when omitted (non-daemon).
2. run_command: deny PowerShell double-quoted `$VAR` expansion inside `ssh` commands.
3. run_command: deny bare `git grep` without `--untracked` (silently misses untracked files).
4. edit/write: protect read-only `kb/raw/` and `kb/baseline/` from edits or overwriting existing files.
5. write_file: deny single-call writes exceeding 12 KB or 320 lines (prevent stream truncation).
6. manage_task: deny high-frequency busy-polling (`Action=status` on the same TaskId > 2 times in 45s).
7. run_command: deny `blackbox_eval.py --stage L2|L3` unless current policy sha256 has a passing `L0` eval_result.json.
8. run_command & edit/write: deny bare execution of `scratch/*.py` probes bypassing `scripts/research_harness.py` (unless `--diag-readonly` or `pytest`), and protect existing `scripts/research_harness.py`, `.agents/PHASE_GATE.json`, `.agents/NICHE_BUDGET.json` from direct edits/overwrites.

Fail-open on unexpected exceptions so hook bugs never brick the agent loop.
"""

from __future__ import annotations

import hashlib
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
L0_STATE_FILE = Path.home() / ".gemini" / "config" / "guardrails_state" / "l0_gate.json"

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
RE_PROTECTED_HARNESS = re.compile(r"(?:^|/)scripts/research_harness\.py$", re.IGNORECASE)
RE_PROTECTED_GATE_JSON = re.compile(r"(?:^|/)\.agents/(?:phase_gate|niche_budget)\.json$", re.IGNORECASE)
RE_BARE_SCRATCH_PY = re.compile(r"(?:^|[\s'\"&])[^\s'\"&;]*scratch[/\\][^\s'\"&;]+\.py\b", re.IGNORECASE)
RE_PYTHON_EXEC = re.compile(r"(?:^|[\s'\"&;])(?:[^\s'\"&;]*[/\\])?(?:python(?:3(?:\.\d+)?)?|py)(?:\.exe)?\b", re.IGNORECASE)
RE_BLACKBOX_EVAL = re.compile(r"blackbox_eval\.py\b", re.IGNORECASE)
RE_EVAL_STAGE = re.compile(r"--stage\s+['\"]?(L[0-3])['\"]?", re.IGNORECASE)
RE_EVAL_POLICY = re.compile(r"--policy\s+(['\"]?)([^\s'\";&|]+)\1", re.IGNORECASE)
RE_EVAL_OUTDIR = re.compile(r"--out-dir\s+(['\"]?)([^\s'\";&|]+)\1", re.IGNORECASE)
RE_PS_VAR_ASSIGN = re.compile(r"\$([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(['\"])([^'\"]+)\2")


def _l0_state_path() -> Path:
    override = os.environ.get("GUARDRAILS_L0_STATE_FILE")
    if override and override.strip():
        return Path(override.strip())
    return L0_STATE_FILE


def _load_json_dict(path: Path) -> dict[str, Any]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
        if isinstance(raw, dict):
            return raw
    except Exception:
        pass
    return {}


def _resolve_cmd_path(raw: str, payload: dict[str, Any], ps_vars: dict[str, str]) -> Path | None:
    token = raw.strip().strip("'\"")
    if token.startswith("$"):
        token = ps_vars.get(token[1:], "")
    if not token or "$" in token:
        return None
    p = Path(token)
    if p.is_absolute():
        return p
    for base in (payload.get("cwd"), *(payload.get("workspacePaths") or ())):
        if isinstance(base, str) and base.strip():
            cand = Path(base.strip()) / p
            if cand.exists():
                return cand
    cwd = payload.get("cwd")
    if isinstance(cwd, str) and cwd.strip():
        return Path(cwd.strip()) / p
    return p


def _check_blackbox_l0_gate(
    cmd: str, payload: dict[str, Any], now: float | None = None
) -> dict[str, Any] | None:
    if not RE_BLACKBOX_EVAL.search(cmd):
        return None
    stages = [m.group(1).upper() for m in RE_EVAL_STAGE.finditer(cmd)]
    pol_match = RE_EVAL_POLICY.search(cmd)
    if not stages or not pol_match:
        return None
    ps_vars = {m.group(1): m.group(3) for m in RE_PS_VAR_ASSIGN.finditer(cmd)}
    policy_path = _resolve_cmd_path(pol_match.group(2), payload, ps_vars)
    if policy_path is None or not policy_path.is_file():
        return None
    norm_pol = _normalize_posix(str(policy_path))
    if "/candidates/_baselines/" in norm_pol.lower():
        return None

    policy_sha = hashlib.sha256(policy_path.read_bytes()).hexdigest()
    policy_mtime = policy_path.stat().st_mtime
    ts = time.time() if now is None else now
    state_path = _l0_state_path()

    # Record L0 runs so async completion can be verified via eval_result.json
    if "L0" in stages:
        out_match = RE_EVAL_OUTDIR.search(cmd)
        out_dir = _resolve_cmd_path(out_match.group(2), payload, ps_vars) if out_match else None
        if out_dir is not None:
            state = _load_json_dict(state_path)
            entries = state.get(policy_sha, [])
            if not isinstance(entries, list):
                entries = []
            out_str = str(out_dir)
            if not any(isinstance(e, dict) and e.get("out_dir") == out_str for e in entries):
                entries.append({"out_dir": out_str, "policy": norm_pol, "ts": ts})
            state[policy_sha] = entries[-8:]
            _save_poll_state(state_path, state)
        # If the same command runs L0 before L2/L3, allow it.
        return None

    if not any(s in ("L2", "L3") for s in stages):
        return None

    state = _load_json_dict(state_path)
    entries = state.get(policy_sha, [])
    if isinstance(entries, list):
        for entry in reversed(entries):
            if not isinstance(entry, dict) or not entry.get("out_dir"):
                continue
            res_file = Path(str(entry["out_dir"])) / "eval_result.json"
            if not res_file.is_file():
                continue
            try:
                if res_file.stat().st_mtime < policy_mtime - 1.0:
                    continue
                res = json.loads(res_file.read_text(encoding="utf-8-sig"))
                if res.get("stage") == "L0" and res.get("status") == "OK":
                    return None
            except Exception:
                continue

    return {
        "decision": "deny",
        "reason": (
            f"[Harness Guardrail] 策略 `{policy_path.name}` 当前内容（sha256={policy_sha[:10]}）尚未通过 `--stage L0` 冒烟验证，"
            "物理禁止直接启动 `--stage L2/L3` 长评测（防止带低级 Bug 白烧数分钟 GPU）。"
            "请先用同一套代码与环境变量跑通 `--stage L0`（~30s，确认 `eval_result.json` 中 `status=OK`）后再启动 L2/L3。"
        ),
    }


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

        # Rule 7: Require passing L0 for current policy sha256 before L2/L3 blackbox_eval
        l0_denial = _check_blackbox_l0_gate(cmd, payload, now=now)
        if l0_denial is not None:
            return l0_denial

        # Rule 8b: Deny bare execution of scratch/*.py probes bypassing scripts/research_harness.py
        if (
            RE_PYTHON_EXEC.search(cmd)
            and RE_BARE_SCRATCH_PY.search(cmd)
            and "research_harness.py" not in cmd.lower()
            and "pytest" not in cmd.lower()
            and "--diag-readonly" not in cmd.lower()
        ):
            return {
                "decision": "deny",
                "reason": (
                    "[Harness Guardrail · Rule 8] 禁止绕开统一运行壳裸跑 `scratch/` 研究脚本。"
                    "请改用 `python scripts/research_harness.py run --mode smoke --prereg <prereg.json>`"
                    "（若确为 ≤15s 纯只读诊断/耗时排查脚本，请显式传入 `--diag-readonly` 标志）。"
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
            # Rule 8a: Protect research_harness.py, PHASE_GATE.json, and NICHE_BUDGET.json
            is_harness = bool(RE_PROTECTED_HARNESS.search(norm))
            is_gate_json = bool(RE_PROTECTED_GATE_JSON.search(norm))
            if is_harness or is_gate_json:
                target = Path(raw_path)
                if not target.is_absolute():
                    cwd = payload.get("cwd")
                    if isinstance(cwd, str) and cwd.strip():
                        target = Path(cwd) / target
                if tool_name in EDIT_TOOLS or target.exists():
                    if is_gate_json:
                        return {
                            "decision": "deny",
                            "reason": (
                                f"[Harness Guardrail · Rule 8] `{norm}` 为受保护的研究状态机锁文件，严禁主 Agent 直接修改。"
                                "请通过 `python scripts/research_harness.py unlock-stage`（凭达标 full_report.json）"
                                "或 `reopen-niche --user-approved` 合法变更。"
                            ),
                        }
                    return {
                        "decision": "deny",
                        "reason": (
                            f"[Harness Guardrail · Rule 8] `{norm}` 为只读保护的统一研究运行壳（防放宽硬阈值），"
                            "严禁未经用户明确指令直接修改。"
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
