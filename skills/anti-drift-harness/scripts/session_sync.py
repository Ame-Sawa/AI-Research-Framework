#!/usr/bin/env python3
"""Global lightweight cross-session sync hook for Antigravity (~/.gemini/config/hooks.json).

Per-workspace isolated state is stored under ~/.gemini/config/session_sync_state/<slug>-<hash>/
so it works across all projects without polluting any repository's git working tree.

Handles:
- SessionStart: injects recent git commits, dirty working tree status, and
  the workspace's rolling .agents/RECENT_CHANGES.md notes (if present).
- PostToolUse: logs in-workspace file edits/writes to live_edits.jsonl.
- PreInvocation: incrementally notifies a session only when *another* session
  in the same workspace modified files since its last invocation (zero overhead otherwise).
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

CONFIG_DIR = Path(__file__).resolve().parent.parent
STATE_ROOT = CONFIG_DIR / "session_sync_state"

MAX_EVENTS_KEEP = 150
MAX_EVENTS_TRIGGER_TRIM = 250
MAX_RECENT_NOTE_LINES = 8
MAX_STATUS_LINES = 20
CURSOR_TTL_SECONDS = 7 * 24 * 3600

# Soft / hard bloat thresholds for workspace memory docs (.agents/*.md)
MEMORY_DOC_SPECS: dict[str, dict[str, int | str]] = {
    ".agents/PLAYBOOK.md": {
        "soft_bytes": 12 * 1024,
        "soft_lines": 120,
        "hard_bytes": 15 * 1024,
        "hard_lines": 160,
        "target_kb": 10,
    },
    ".agents/DEAD_ENDS.md": {
        "soft_bytes": 10 * 1024,
        "soft_lines": 110,
        "hard_bytes": 12 * 1024,
        "hard_lines": 140,
        "target_kb": 8,
    },
}
RECENT_CHANGES_REL = ".agents/RECENT_CHANGES.md"
RECENT_CHANGES_MAX_ENTRIES = 15


def _resolve_workspace_root(payload: dict[str, Any]) -> Path | None:
    candidates: list[str] = []
    ws_paths = payload.get("workspacePaths")
    if isinstance(ws_paths, list):
        for item in ws_paths:
            if isinstance(item, str) and item.strip():
                candidates.append(item.strip())
    cwd = payload.get("cwd")
    if isinstance(cwd, str) and cwd.strip():
        candidates.append(cwd.strip())

    for raw in candidates:
        try:
            p = Path(raw).resolve()
            if p.is_dir():
                return p
        except Exception:
            continue
    return None


def _workspace_state_dir(ws_root: Path) -> Path:
    norm = os.path.normcase(str(ws_root.resolve()))
    digest = hashlib.sha1(norm.encode("utf-8")).hexdigest()[:10]
    slug = "".join(ch if ch.isalnum() or ch in ("-", "_") else "_" for ch in ws_root.name)[:32] or "workspace"
    return STATE_ROOT / f"{slug}-{digest}"


def _ensure_dirs(state_dir: Path) -> None:
    state_dir.mkdir(parents=True, exist_ok=True)
    (state_dir / "cursors").mkdir(parents=True, exist_ok=True)


def _run_git(ws_root: Path, args: list[str], timeout: float = 2.0) -> str:
    try:
        proc = subprocess.run(
            ["git", "-c", "safe.directory=*", *args],
            cwd=str(ws_root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
        )
        if proc.returncode != 0:
            return ""
        return proc.stdout.strip()
    except Exception:
        return ""


def _read_recent_notes(ws_root: Path, limit: int = MAX_RECENT_NOTE_LINES) -> list[str]:
    notes_file = ws_root / ".agents" / "RECENT_CHANGES.md"
    if not notes_file.is_file():
        return []
    notes: list[str] = []
    try:
        for raw in notes_file.read_text(encoding="utf-8", errors="replace").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or line.startswith("<!--"):
                continue
            notes.append(line)
            if len(notes) >= limit:
                break
    except Exception:
        return []
    return notes


def _count_recent_entries(text: str) -> int:
    count = 0
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or line.startswith("<!--") or line.startswith(">"):
            continue
        count += 1
    return count


def _inspect_memory_doc_warning(ws_root: Path, rel_path: str) -> str | None:
    norm_rel = rel_path.replace("\\", "/")
    path_lower = norm_rel.lower()

    if path_lower == RECENT_CHANGES_REL.lower():
        fp = ws_root / ".agents" / "RECENT_CHANGES.md"
        if not fp.is_file():
            return None
        try:
            text = fp.read_text(encoding="utf-8-sig", errors="replace")
            count = _count_recent_entries(text)
            if count > RECENT_CHANGES_MAX_ENTRIES:
                return (
                    f"- `{RECENT_CHANGES_REL}` 当前共 {count} 条（上限 ≤ {RECENT_CHANGES_MAX_ENTRIES} 条），"
                    "请删除底部最旧条目使其回到 ≤ 15 条。"
                )
        except Exception:
            return None
        return None

    for canonical_rel, spec in MEMORY_DOC_SPECS.items():
        if path_lower == canonical_rel.lower():
            fp = ws_root / Path(canonical_rel)
            if not fp.is_file():
                return None
            try:
                raw_bytes = fp.read_bytes()
                byte_len = len(raw_bytes)
                text = raw_bytes.decode("utf-8-sig", errors="replace")
                line_count = text.count("\n") + (1 if text else 0)
            except Exception:
                return None
            soft_b = int(spec["soft_bytes"])
            soft_l = int(spec["soft_lines"])
            hard_b = int(spec["hard_bytes"])
            hard_l = int(spec["hard_lines"])
            target_kb = int(spec["target_kb"])
            if byte_len > soft_b or line_count > soft_l:
                over_hard = byte_len > hard_b or line_count > hard_l
                level = "已超硬上限（后续净增将被拦截）" if over_hard else "已达软阈值"
                return (
                    f"- `{canonical_rel}` {level}：{byte_len / 1024:.1f} KB / {line_count} 行"
                    f"（软阈值 {soft_b // 1024} KB / {soft_l} 行，硬上限 {hard_b // 1024} KB / {hard_l} 行）。"
                    f"请在本轮收尾前做一次瘦身提纯（把历史波次流水账归并为可复用规律、禁忌与现役模板，压回 ≤ {target_kb} KB）。"
                )
            return None
    return None


def _scan_all_memory_doc_warnings(ws_root: Path) -> list[str]:
    warnings: list[str] = []
    for rel in (*MEMORY_DOC_SPECS.keys(), RECENT_CHANGES_REL):
        msg = _inspect_memory_doc_warning(ws_root, rel)
        if msg:
            warnings.append(msg)
    return warnings


def _pending_bloat_path(state_dir: Path, cid: str) -> Path:
    safe_cid = "".join(ch for ch in cid if ch.isalnum() or ch in ("-", "_"))[:64] or "unknown"
    return state_dir / "cursors" / f"{safe_cid}.bloat.json"


def _record_pending_bloat_check(state_dir: Path, cid: str, rel_path: str) -> None:
    if not cid:
        return
    try:
        _ensure_dirs(state_dir)
        p = _pending_bloat_path(state_dir, cid)
        existing: list[str] = []
        if p.is_file():
            raw = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(raw, list):
                existing = [str(x) for x in raw if isinstance(x, str)]
        if rel_path not in existing:
            existing.append(rel_path)
        p.write_text(json.dumps(existing, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass


def _pop_pending_bloat_checks(state_dir: Path, cid: str) -> list[str]:
    if not cid:
        return []
    p = _pending_bloat_path(state_dir, cid)
    if not p.is_file():
        return []
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
        p.unlink(missing_ok=True)
        if isinstance(raw, list):
            return [str(x) for x in raw if isinstance(x, str)]
    except Exception:
        p.unlink(missing_ok=True)
    return []


def _cursor_path(state_dir: Path, cid: str) -> Path:
    safe_cid = "".join(ch for ch in cid if ch.isalnum() or ch in ("-", "_"))[:64] or "unknown"
    return state_dir / "cursors" / f"{safe_cid}.txt"


def _read_cursor(state_dir: Path, cid: str) -> float | None:
    path = _cursor_path(state_dir, cid)
    if not path.is_file():
        return None
    try:
        return float(path.read_text(encoding="utf-8").strip())
    except Exception:
        return None


def _write_cursor(state_dir: Path, cid: str, ts: float) -> None:
    try:
        _ensure_dirs(state_dir)
        _cursor_path(state_dir, cid).write_text(repr(float(ts)), encoding="utf-8")
    except Exception:
        pass


def _cleanup_old_cursors(state_dir: Path, now: float) -> None:
    try:
        cursors_dir = state_dir / "cursors"
        if not cursors_dir.is_dir():
            return
        for p in cursors_dir.iterdir():
            if p.is_file() and (now - p.stat().st_mtime) > CURSOR_TTL_SECONDS:
                p.unlink(missing_ok=True)
    except Exception:
        pass


def _read_events(state_dir: Path) -> list[dict[str, Any]]:
    events_file = state_dir / "live_edits.jsonl"
    if not events_file.is_file():
        return []
    events: list[dict[str, Any]] = []
    try:
        for line in events_file.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
                if isinstance(obj, dict):
                    events.append(obj)
            except Exception:
                continue
    except Exception:
        return []
    return events


def _append_event(state_dir: Path, event: dict[str, Any]) -> None:
    try:
        _ensure_dirs(state_dir)
        events_file = state_dir / "live_edits.jsonl"
        with events_file.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(event, ensure_ascii=False) + "\n")
        lines = events_file.read_text(encoding="utf-8", errors="replace").splitlines()
        if len(lines) > MAX_EVENTS_TRIGGER_TRIM:
            tmp = events_file.with_suffix(".jsonl.tmp")
            tmp.write_text("\n".join(lines[-MAX_EVENTS_KEEP:]) + "\n", encoding="utf-8")
            os.replace(tmp, events_file)
    except Exception:
        pass


def _extract_target_path(tool_args: dict[str, Any]) -> str | None:
    for key in ("Path", "TargetFile", "path", "file_path", "FilePath"):
        val = tool_args.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return None


def _normalize_workspace_rel_path(ws_root: Path, raw_path: str) -> str | None:
    try:
        p = Path(raw_path)
        if not p.is_absolute():
            p = (ws_root / p).resolve()
        else:
            p = p.resolve()
        rel = p.relative_to(ws_root.resolve()).as_posix()
        return rel
    except Exception:
        return None


def _handle_session_start(ws_root: Path, state_dir: Path, payload: dict[str, Any]) -> dict[str, Any]:
    now = time.time()
    cid = str(payload.get("conversationId") or "")
    events = _read_events(state_dir)
    latest_ts = max((float(e.get("ts", 0.0)) for e in events), default=now)
    if cid:
        _write_cursor(state_dir, cid, max(now, latest_ts))
    _cleanup_old_cursors(state_dir, now)

    sections: list[str] = ["[跨会话工作区同步快照]"]

    notes = _read_recent_notes(ws_root, MAX_RECENT_NOTE_LINES)
    if notes:
        sections.append("最近交接记录 (.agents/RECENT_CHANGES.md):\n" + "\n".join(notes))

    doc_warnings = _scan_all_memory_doc_warnings(ws_root)
    if doc_warnings:
        sections.append("知识文档体量告警:\n" + "\n".join(doc_warnings))

    git_log = _run_git(
        ws_root,
        ["log", "-n", "8", "--date=format:%m-%d %H:%M", "--pretty=format:- %h %ad %s"],
    )
    if git_log:
        sections.append("最近 Git 提交:\n" + git_log)

    git_status = _run_git(ws_root, ["status", "--short"])
    if git_status:
        status_lines = git_status.splitlines()
        shown = status_lines[:MAX_STATUS_LINES]
        extra = len(status_lines) - len(shown)
        block = "\n".join(shown)
        if extra > 0:
            block += f"\n... 及其他 {extra} 项未提交变更"
        sections.append("当前未提交变更 (git status --short):\n" + block)

    if len(sections) == 1:
        return {}

    return {
        "injectSteps": [
            {
                "systemMessage": {
                    "systemMessage": "\n\n".join(sections),
                }
            }
        ]
    }


def _handle_post_tool_use(ws_root: Path, state_dir: Path, payload: dict[str, Any]) -> dict[str, Any]:
    if payload.get("error"):
        return {}
    tool_call = payload.get("toolCall")
    if not isinstance(tool_call, dict):
        return {}
    args = tool_call.get("args")
    if not isinstance(args, dict):
        return {}
    raw_path = _extract_target_path(args)
    if not raw_path:
        return {}

    rel_path = _normalize_workspace_rel_path(ws_root, raw_path)
    if not rel_path or rel_path.startswith(".agents/.session_sync/"):
        return {}

    now = time.time()
    cid = str(payload.get("conversationId") or "unknown")
    tool_name = str(tool_call.get("name") or "edit")
    _append_event(
        state_dir,
        {
            "ts": now,
            "time": time.strftime("%H:%M:%S", time.localtime(now)),
            "cid": cid,
            "tool": tool_name,
            "path": rel_path,
        },
    )
    if _inspect_memory_doc_warning(ws_root, rel_path) is not None:
        _record_pending_bloat_check(state_dir, cid, rel_path)
    return {}


def _handle_pre_invocation(ws_root: Path, state_dir: Path, payload: dict[str, Any]) -> dict[str, Any]:
    cid = str(payload.get("conversationId") or "")
    if not cid:
        return {}

    messages: list[str] = []

    pending_docs = _pop_pending_bloat_checks(state_dir, cid)
    if pending_docs:
        bloat_lines = [
            msg
            for rel in pending_docs
            if (msg := _inspect_memory_doc_warning(ws_root, rel)) is not None
        ]
        if bloat_lines:
            messages.append("[知识文档体量提醒]\n" + "\n".join(bloat_lines))

    now = time.time()
    last_seen = _read_cursor(state_dir, cid)
    events = _read_events(state_dir)
    latest_ts = max((float(e.get("ts", 0.0)) for e in events), default=now)

    if last_seen is None:
        _write_cursor(state_dir, cid, max(now, latest_ts))
    else:
        new_external = [
            e for e in events if float(e.get("ts", 0.0)) > last_seen and str(e.get("cid", "")) != cid
        ]
        if new_external:
            _write_cursor(state_dir, cid, max(last_seen, latest_ts))

            latest_by_path: dict[str, dict[str, Any]] = {}
            for e in new_external:
                p = str(e.get("path") or "")
                if p:
                    latest_by_path[p] = e

            lines = [
                "[跨会话同步提醒] 上次调用后，其他会话修改了以下文件（如需基于其内容判断或编辑，请先重新读取）："
            ]
            touched_recent_notes = False
            for p, e in latest_by_path.items():
                short_cid = str(e.get("cid") or "?")[:6]
                t = str(e.get("time") or "")
                tool = str(e.get("tool") or "edit")
                lines.append(f"- {t} [会话 {short_cid}] {p} ({tool})")
                if p == ".agents/RECENT_CHANGES.md":
                    touched_recent_notes = True

            if touched_recent_notes:
                top_notes = _read_recent_notes(ws_root, 3)
                if top_notes:
                    lines.append("最新交接条目:\n" + "\n".join(top_notes))
            messages.append("\n".join(lines))

    if not messages:
        return {}

    return {
        "injectSteps": [
            {
                "systemMessage": {
                    "systemMessage": "\n\n".join(messages),
                }
            }
        ]
    }


def main() -> None:
    try:
        raw = sys.stdin.read()
        payload = json.loads(raw) if raw.strip() else {}
        if not isinstance(payload, dict):
            payload = {}
        ws_root = _resolve_workspace_root(payload)
        if ws_root is None:
            sys.stdout.write("{}")
            return

        state_dir = _workspace_state_dir(ws_root)
        event_name = str(payload.get("hookEventName") or "")

        if event_name == "SessionStart":
            result = _handle_session_start(ws_root, state_dir, payload)
        elif event_name == "PostToolUse":
            result = _handle_post_tool_use(ws_root, state_dir, payload)
        elif event_name == "PreInvocation":
            result = _handle_pre_invocation(ws_root, state_dir, payload)
        else:
            result = {}
    except Exception:
        result = {}

    sys.stdout.write(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
