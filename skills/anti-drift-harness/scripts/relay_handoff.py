#!/usr/bin/env python3
"""Unattended session relay handoff for anti-drift-harness.

When a long-running conversation approaches the Context Rot critical threshold
(default 220k tokens), the agent writes a concise `.agents/HANDOFF.md` and
invokes this script to spawn a clean 0-token continuation conversation via
Antigravity's local `ConversationService/CreateConversation` HTTP+JSON API.

Built-in safety rails:
1. Refuses to relay if `.agents/.gate_lock.json` contains active L2 plateau locks
   (prevents blindly carrying a stalled heuristic loop into a new session).
2. Enforces a `max_relays` generation cap in `.agents/.relay_state.json` to
   prevent runaway recursive session spawning.
3. Verifies `.agents/HANDOFF.md` exists and is non-empty before spawning.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

DEFAULT_ANCHORS = ("AGENTS.md", "docs/architecture/master_plan.md", ".agents/master_plan.md")
DEFAULT_RELAY_CFG = {
    "max_relays": 5,
    "model": "pro",
    "handoff_file": ".agents/HANDOFF.md",
}


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _read_json(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _load_project_settings(ws: Path) -> tuple[list[str], dict[str, Any]]:
    cfg = _read_json(ws / ".agents" / "DRIFT_GUARD.json")
    anchors = cfg.get("anchor_docs")
    if not isinstance(anchors, list) or not anchors:
        anchors = [doc for doc in DEFAULT_ANCHORS if (ws / doc).is_file()]
    relay_cfg = dict(DEFAULT_RELAY_CFG)
    if isinstance(cfg.get("relay"), dict):
        relay_cfg.update(cfg["relay"])
    return [str(a).replace("\\", "/") for a in anchors], relay_cfg


def _default_http_post(url: str, headers: dict[str, str], body: dict[str, Any], timeout: float = 10.0) -> dict[str, Any]:
    req = urllib.request.Request(
        url,
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
        return json.loads(raw) if raw.strip() else {}


def _extract_readable_topic(handoff_path: Path) -> str | None:
    try:
        lines = handoff_path.read_text(encoding="utf-8", errors="replace").splitlines()
    except Exception:
        return None
    in_next = False
    for raw in lines:
        s = raw.strip()
        if not s:
            continue
        if s.startswith("##") and ("下一步" in s or "目标" in s or "任务" in s):
            in_next = True
            continue
        if in_next:
            if s.startswith("#"):
                break
            cleaned = s.lstrip("-*0123456789.、` ").strip()
            if cleaned and cleaned not in ("（请核对总纲后推进下一里程碑）", "（未填写）"):
                return cleaned[:18]
    for raw in lines:
        s = raw.strip()
        if s.startswith("# "):
            title = s[2:].strip()
            if title and title.lower() != "session relay handoff":
                return title[:18]
    return None


def _write_handoff_if_given(handoff_path: Path, summary: str | None, next_action: str | None, rejected: str | None) -> None:
    if not (summary or next_action or rejected):
        return
    handoff_path.parent.mkdir(parents=True, exist_ok=True)
    sections = [
        "# Session Relay Handoff",
        f"\n> Generated at: {_utc_now()}",
        "\n## 当前阶段结论与指标",
        summary.strip() if summary else "（未填写）",
        "\n## 已证伪路线 / 不可重复踩坑",
        rejected.strip() if rejected else "（无）",
        "\n## 下一步精确动作",
        next_action.strip() if next_action else "（请核对总纲后推进下一里程碑）",
    ]
    handoff_path.write_text("\n".join(sections) + "\n", encoding="utf-8")


def trigger_relay(
    workspace_root: str | Path,
    *,
    title: str | None = None,
    model: str | None = None,
    max_relays: int | None = None,
    handoff_relpath: str | None = None,
    summary: str | None = None,
    next_action: str | None = None,
    rejected: str | None = None,
    force: bool = False,
    dry_run: bool = False,
    env: dict[str, str] | None = None,
    http_post: Callable[[str, dict[str, str], dict[str, Any]], dict[str, Any]] | None = None,
) -> tuple[int, dict[str, Any]]:
    ws = Path(workspace_root).resolve()
    env_map = env if env is not None else dict(os.environ)
    anchors, relay_cfg = _load_project_settings(ws)

    cap = int(max_relays if max_relays is not None else relay_cfg["max_relays"])
    chosen_model = str(model if model is not None else relay_cfg["model"])
    handoff_rel = str(handoff_relpath or relay_cfg["handoff_file"]).replace("\\", "/")
    handoff_path = ws / handoff_rel

    _write_handoff_if_given(handoff_path, summary, next_action, rejected)

    # Guardrail 1: Hand-off document must exist and be non-empty
    if not handoff_path.is_file() or not handoff_path.read_text(encoding="utf-8", errors="replace").strip():
        return 2, {"error": f"交接单不存在或为空：{handoff_rel}。请先落盘阶段结论与下一步动作后再接力。"}

    # Guardrail 2: Block relay when L2 plateau lock is active (unless --force)
    lock_data = _read_json(ws / ".agents" / ".gate_lock.json")
    active_locks = lock_data.get("locks")
    if isinstance(active_locks, dict) and active_locks and not force:
        locked_keys = ", ".join(active_locks.keys())
        return 3, {
            "error": (
                f"检测到未解除的 L2 平台期硬锁（{locked_keys}），禁止自动接力续跑。"
                "请先完成零上下文审查或由用户确认切换新路线后再接力（或显式使用 --force）。"
            )
        }

    # Guardrail 3: Generation cap check
    state_path = ws / ".agents" / ".relay_state.json"
    state = _read_json(state_path)
    relay_count = int(state.get("relay_count", 0))
    chain_id = str(state.get("chain_id") or uuid.uuid4().hex[:10])
    history = state.get("history") if isinstance(state.get("history"), list) else []

    if relay_count >= cap and not force:
        return 4, {
            "error": (
                f"已达到最大连续自动接力上限（{relay_count}/{cap}，chain={chain_id}）。"
                "为防失控空转，已强制停机等待人工复核；确认无误后可用 `--reset` 重置接力计数。"
            )
        }

    next_gen = relay_count + 1
    from_cid = env_map.get("ANTIGRAVITY_CONVERSATION_ID", "unknown")
    project_id = env_map.get("ANTIGRAVITY_PROJECT_ID", "")
    ls_addr = env_map.get("ANTIGRAVITY_LS_ADDRESS", "").strip()
    csrf = env_map.get("ANTIGRAVITY_CSRF_TOKEN", "").strip()

    topic = (title or "").strip() or _extract_readable_topic(handoff_path) or "任务接力"
    full_title = f"[接力 #{next_gen}] {ws.name} · {topic}"
    anchor_text = ", ".join(anchors) if anchors else "项目总纲（如 AGENTS.md）"
    prompt_text = (
        f"[Relay #{next_gen}/{cap} | chain={chain_id}] 接力自上一会话 `{from_cid}`。\n"
        f"请先使用 `read_file` 读取：\n"
        f"1. 核心锚点文档：{anchor_text}\n"
        f"2. 交接单：`{handoff_rel}`\n\n"
        f"严格核对硬红线与已证伪路线后，直接执行交接单中的「下一步精确动作」。"
    )

    body: dict[str, Any] = {
        "title": full_title,
        "model": chosen_model,
        "tags": ["anti-drift-relay", f"chain-{chain_id}"],
        "prompt": [{"text": prompt_text}],
    }
    if project_id:
        body["projectId"] = project_id

    if dry_run:
        return 0, {"dry_run": True, "next_generation": next_gen, "max_relays": cap, "request": body}

    if not ls_addr or not csrf:
        return 5, {
            "error": (
                "缺少 Antigravity 本地服务环境变量（ANTIGRAVITY_LS_ADDRESS / ANTIGRAVITY_CSRF_TOKEN），"
                "无法调用 CreateConversation。请在 Antigravity 会话内执行，或改用手动 /compact。"
            )
        }

    url = f"http://{ls_addr}/product.v1.ConversationService/CreateConversation"
    headers = {
        "Content-Type": "application/json",
        "Connect-Protocol-Version": "1",
        "x-antigravity-csrf-token": csrf,
    }
    poster = http_post or _default_http_post
    try:
        resp = poster(url, headers, body)
    except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
        return 6, {"error": f"调用 CreateConversation 失败：{exc}"}

    conv = resp.get("conversation") if isinstance(resp, dict) else None
    new_cid = str(conv.get("id") or conv.get("conversationId") or "unknown") if isinstance(conv, dict) else "unknown"

    history.append(
        {
            "generation": next_gen,
            "ts": _utc_now(),
            "from_cid": from_cid,
            "to_cid": new_cid,
            "handoff_file": handoff_rel,
            "model": chosen_model,
        }
    )
    new_state = {
        "schema_version": "1.0",
        "chain_id": chain_id,
        "relay_count": next_gen,
        "max_relays": cap,
        "history": history[-20:],
    }
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text(json.dumps(new_state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    return 0, {
        "ok": True,
        "generation": next_gen,
        "max_relays": cap,
        "chain_id": chain_id,
        "new_conversation_id": new_cid,
        "title": full_title,
        "handoff_file": handoff_rel,
    }


def reset_relay_state(workspace_root: str | Path) -> int:
    state_path = Path(workspace_root).resolve() / ".agents" / ".relay_state.json"
    if state_path.is_file():
        state_path.unlink()
        print(f"[OK] Reset relay state: {state_path}")
    else:
        print(f"[OK] No relay state to reset at {state_path}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Spawn a clean 0-token relay conversation via Antigravity ConversationService.")
    parser.add_argument("--workspace", default=".", help="Workspace root directory")
    parser.add_argument("--title", default=None, help="Base title for the new relay conversation")
    parser.add_argument("--model", default=None, help="Model alias or ID (default from DRIFT_GUARD.json or 'pro')")
    parser.add_argument("--max-relays", type=int, default=None, help="Override max_relays generation cap")
    parser.add_argument("--handoff", default=None, help="Handoff markdown path relative to workspace")
    parser.add_argument("--summary", default=None, help="Optional: write current stage summary into handoff file")
    parser.add_argument("--rejected", default=None, help="Optional: write falsified routes into handoff file")
    parser.add_argument("--next-action", default=None, help="Optional: write exact next action into handoff file")
    parser.add_argument("--force", action="store_true", help="Bypass L2 lock or max_relays cap")
    parser.add_argument("--dry-run", action="store_true", help="Validate and print request payload without calling API")
    parser.add_argument("--reset", action="store_true", help="Reset .agents/.relay_state.json counter and exit")
    args = parser.parse_args(argv)

    if args.reset:
        return reset_relay_state(args.workspace)

    code, result = trigger_relay(
        args.workspace,
        title=args.title,
        model=args.model,
        max_relays=args.max_relays,
        handoff_relpath=args.handoff,
        summary=args.summary,
        rejected=args.rejected,
        next_action=args.next_action,
        force=args.force,
        dry_run=args.dry_run,
    )
    stream = sys.stdout if code == 0 else sys.stderr
    stream.write(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
