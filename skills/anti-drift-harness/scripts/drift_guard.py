"""Antigravity lifecycle hooks for the anti-drift harness."""

import hashlib
import json
import ntpath
import os
import posixpath
import re
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

EDIT_TOOLS = ("edit_file", "write_file", "replace_file_content",
              "multi_replace_file_content", "write_to_file")
POST_TOOLS = ("read_file", "run_command", *EDIT_TOOLS, "invoke_subagent")
EVENTS = ("PreToolUse", "PreInvocation", "PostToolUse")
ANCHORS = ("AGENTS.md", "docs/architecture/master_plan.md", ".agents/master_plan.md")
DEFAULTS = {
    "thresholds": {
        "steps_since_anchor_warn": 25,
        "context_tokens_warn": 120000,
        "context_tokens_critical": 220000,
        "max_patch_cycles_without_anchor": 4,
        "max_cross_relay_patch_cycles": 8,
        "slow_run_warn_seconds": 300,
        "slow_run_warn_streak": 2,
        "readonly_audit_warn_streak": 2,
    },
    "watched_extensions": (".py", ".cs", ".ts", ".tsx", ".cpp", ".hlsl"),
    "ignore_path_prefixes": (".agents/", "docs/", "tests/"),
    "lock_unlock_mode": "subagent_or_manual",
}
STATE_DEFAULTS = {
    "steps_since_anchor": 0,
    "last_anchor_read_ts": 0.0,
    "last_warn_step": -999,
    "last_critical_warn_ts": 0.0,
    "last_critical_warn_step": -999,
    "last_slow_run_warn_key": "",
    "readonly_audit_streak": 0,
    "readonly_audit_last_ts": 0.0,
    "last_readonly_audit_warn_streak": 0,
    "total_steps": 0,
}
RE_CODEX_EXEC = re.compile(r"\bcodex(?:\.exe)?\b[^\r\n]*\bexec\b", re.IGNORECASE)
RE_READONLY_SANDBOX = re.compile(
    r"(?:^|\s)(?:-s|--sandbox)(?:\s+|=)['\"]?read-only['\"]?(?=\s|[;|&]|$)", re.IGNORECASE
)
RE_AUDIT_STREAK_RESET = re.compile(
    r"\bgit\s+commit\b|\brecord-audit\b|research_harness\.py\b[^\r\n]*\brun\b"
    r"|blackbox_eval\.py\b|colab_dispatch\.py\b[^\r\n]*\brun\b"
    r"|issue_audit_signoff\.py\b[^\r\n]*\bissue\b|evaluate_(?:oos|frozen)\.py\b",
    re.IGNORECASE,
)
AUDIT_STREAK_TTL_SECONDS = 3600.0


def is_readonly_codex_audit(cmd):
    if not isinstance(cmd, str) or not cmd.strip():
        return False
    return bool(RE_CODEX_EXEC.search(cmd) and RE_READONLY_SANDBOX.search(cmd))


def resets_readonly_audit_streak(cmd):
    if not isinstance(cmd, str) or not cmd.strip():
        return False
    return bool(RE_AUDIT_STREAK_RESET.search(cmd))


def read_object(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return {}
    if not isinstance(data, dict):
        raise ValueError(f"Expected a JSON object in {path}")
    return data


def save_state(path, state):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False, mode="w",
                                     encoding="utf-8", newline="\n") as stream:
        temporary = Path(stream.name)
        try:
            json.dump(state, stream, ensure_ascii=False)
            stream.close()
            temporary.replace(path)
        finally:
            stream.close()
            temporary.unlink(missing_ok=True)


def normalize_path(path, windows=False):
    path = path.replace("\\", "/")
    if windows or ntpath.splitdrive(path)[0]:
        return ntpath.normpath(path).replace("\\", "/").casefold()
    return posixpath.normpath(path)


def is_within(path, root):
    return path == root or path.startswith(root.rstrip("/") + "/")


def workspace_for(payload):
    roots = [Path(root.replace("\\", "/")).absolute() for root in payload.get("workspacePaths", [])]
    cwd = payload.get("cwd")
    if cwd:
        cwd = Path(cwd.replace("\\", "/")).absolute()
        matching = [root for root in roots if is_within(
            normalize_path(cwd.as_posix(), os.name == "nt"),
            normalize_path(root.as_posix(), os.name == "nt"),
        )]
        if matching:
            root = max(matching, key=lambda path: len(path.parts))
            return root, cwd
    root = roots[0] if roots else cwd
    if root is None:
        raise ValueError("Missing workspace")
    return root, root


def relative_path(path, root, base, windows):
    path = path.replace("\\", "/")
    if not (posixpath.isabs(path) or ntpath.splitdrive(path)[0]):
        path = posixpath.join(base, path)
    elif windows and path.startswith("/") and not path.startswith("//"):
        path = ntpath.splitdrive(base)[0] + path
    path = normalize_path(path, windows)
    if path == root:
        return "."
    if is_within(path, root):
        return path[len(root.rstrip("/")) + 1:]
    return path


def tool_path(tool, root, cwd, windows):
    args = {key.replace("_", "").casefold(): value for key, value in tool["args"].items()}
    for key in ("path", "targetfile", "filepath", "absolutepath", "file", "targetpath"):
        if args.get(key):
            return relative_path(args[key], root, cwd, windows)
    return None


def context_tokens(brain_root, cid):
    path = brain_root / cid / ".system_generated" / "logs" / "transcript.jsonl"
    try:
        with path.open("rb") as stream:
            start = max(0, stream.seek(0, os.SEEK_END) - 16 * 1024)
            partial = False
            if start:
                stream.seek(start - 1)
                partial = stream.read(1) != b"\n"
            else:
                stream.seek(0)
            lines = stream.read(16 * 1024).split(b"\n")
    except FileNotFoundError:
        return 0
    for line in reversed(lines[int(partial):]):
        try:
            data = json.loads(line.decode("utf-8-sig"))
        except (UnicodeError, json.JSONDecodeError):
            continue
        if isinstance(data, dict) and ("input_tokens" in data or "cache_read_tokens" in data):
            return data.get("input_tokens", 0) + data.get("cache_read_tokens", 0)
    return 0


def fallback(event):
    return {"decision": "allow"} if event == "PreToolUse" else {}


def injected(message):
    return {"injectSteps": [{"systemMessage": {"systemMessage": message}}]}


def relay_context(workspace, cid, config):
    relay_state = read_object(workspace / ".agents" / ".relay_state.json")
    history = relay_state.get("history")
    is_relay = isinstance(history, list) and any(
        isinstance(item, dict) and item.get("to_cid") == cid for item in history
    )
    relay_count = int(relay_state.get("relay_count", 0) or 0)
    relay_cfg = config.get("relay") if isinstance(config.get("relay"), dict) else {}
    max_relays = int(relay_cfg.get("max_relays") or relay_state.get("max_relays") or 5)
    return is_relay, relay_count, max_relays


def slow_run_streak(workspace, thresholds, now):
    min_secs = int(thresholds.get("slow_run_warn_seconds", 300) or 0)
    streak = int(thresholds.get("slow_run_warn_streak", 2) or 0)
    if min_secs <= 0 or streak <= 0:
        return None
    board = read_object(workspace / ".agents" / "PARALLEL_BOARD.json")
    raw_runs = board.get("runs") if isinstance(board, dict) else None
    if isinstance(raw_runs, dict):
        items = list(raw_runs.values())
    elif isinstance(raw_runs, list):
        items = raw_runs
    else:
        return None
    finished = []
    for item in items:
        if not isinstance(item, dict) or item.get("status") != "DONE":
            continue
        start_s, end_s = item.get("started_at"), item.get("finished_at")
        if not isinstance(start_s, str) or not isinstance(end_s, str):
            continue
        try:
            t0 = datetime.fromisoformat(start_s.replace("Z", "+00:00")).timestamp()
            t1 = datetime.fromisoformat(end_s.replace("Z", "+00:00")).timestamp()
        except ValueError:
            continue
        if t1 >= t0:
            finished.append((t1, t1 - t0, str(item.get("run_id") or "")))
    if len(finished) < streak:
        return None
    finished.sort(key=lambda row: row[0])
    tail = finished[-streak:]
    if abs(now - tail[-1][0]) > 3600:
        return None
    if not all(dur >= min_secs for _, dur, _ in tail):
        return None
    key = "|".join(f"{rid}:{int(end_ts)}" for end_ts, _, rid in tail)
    summary = ", ".join(f"{rid}({dur / 60:.1f}m)" for _, dur, rid in tail)
    return key, summary, min_secs


def invocation(state, thresholds, anchors, tokens, now, relay_info=None, slow_info=None):
    steps = state["total_steps"]
    if tokens >= thresholds["context_tokens_critical"]:
        if (now - state["last_critical_warn_ts"] >= 180
                or steps - state["last_critical_warn_step"] >= 5):
            state["last_critical_warn_ts"] = now
            state["last_critical_warn_step"] = steps
            is_relay, relay_count, max_relays = relay_info or (False, 0, 5)
            if is_relay and relay_count >= max_relays:
                return injected(
                    f"上下文已达 {tokens:,} tokens（进入 Context Rot 高危区），"
                    f"且当前接力链已达最大连续上限（{relay_count}/{max_relays}）。"
                    "请先将阶段结论、已证伪路线与下一步精确动作写入 `.agents/HANDOFF.md` 后直接停机汇报，"
                    "等待用户复核或运行 `relay_handoff.py --reset` 开启新链（切勿继续硬拖或盲目 --force）。"
                )
            if is_relay:
                return injected(
                    f"上下文已达 {tokens:,} tokens（进入 Context Rot 高危区）。"
                    f"当前会话处于自动接力链中（{relay_count}/{max_relays}），即使中途有用户插话，"
                    "也请在本步收尾后立即将阶段结论、已证伪路线与下一步动作写入 `.agents/HANDOFF.md`，"
                    "并直接运行 `~/.codex/skills/anti-drift-harness/scripts/relay_handoff.py --title \"<简短中文主题>\"` "
                    "自动开启下一代 0-token 接力会话后结束本会话（不要停下来让用户手动 /compact）。"
                )
            return injected(
                f"上下文已达 {tokens:,} tokens（进入 Context Rot 高危区）。"
                "若为无人值守长任务：请先将阶段结论、已证伪路线与下一步动作写入 `.agents/HANDOFF.md`，"
                "再运行 `~/.codex/skills/anti-drift-harness/scripts/relay_handoff.py --title \"<简短中文主题>\"` 自动开启 0-token 接力新会话并结束本会话；"
                "若为交互式会话：请落盘后执行 `/compact`。"
            )
    elif (state["steps_since_anchor"] >= thresholds["steps_since_anchor_warn"]
          or tokens >= thresholds["context_tokens_warn"]):
        if steps - state["last_warn_step"] >= 10:
            state["last_warn_step"] = steps
            return injected(
                f"距上次读取锚点已执行 {state['steps_since_anchor']} 步，上下文 {tokens:,} tokens。\n"
                f"锚点文档：{anchors}。\n"
                "请使用 read_file 回读锚点，并核对当前路线与约束。"
            )
    if slow_info is not None:
        key, summary, min_secs = slow_info
        if key and state.get("last_slow_run_warn_key") != key:
            state["last_slow_run_warn_key"] = key
            return injected(
                f"连续 {thresholds.get('slow_run_warn_streak', 2)} 轮实验耗时 >{min_secs // 60}m（{summary}）。"
                "放量前先用 15s 拆分确认是物理必要算力（放行/优先上 Colab）还是 CPU/缓存空转（满足回本公式则先修再跑）。"
            )
    audit_limit = int(thresholds.get("readonly_audit_warn_streak", 2) or 0)
    audit_streak = int(state.get("readonly_audit_streak", 0) or 0)
    audit_last_ts = float(state.get("readonly_audit_last_ts", 0.0) or 0.0)
    if (audit_limit > 0 and audit_streak >= audit_limit
            and (audit_last_ts <= 0 or now - audit_last_ts <= AUDIT_STREAK_TTL_SECONDS)
            and int(state.get("last_readonly_audit_warn_streak", 0) or 0) != audit_streak):
        state["last_readonly_audit_warn_streak"] = audit_streak
        return injected(
            f"本会话已连续执行 {audit_streak} 轮只读审计（codex read-only）：\n"
            "- 若仍在关闭真实 P0/P1 阻断（数据泄漏/物理数学错/必崩/核心契约违约/实盘资金漏洞），请继续修完复审不要停；\n"
            "- 若真 P0/P1 已清零、仅剩 P2_NIT 或单机 Non-Goals（本地防手改/<1e-6 浮点末位/未改区防御胶水），"
            "请留档放行，勿为追“0 P2”循环；复审请锁定修复 Diff（DIFF_SCOPED_REAUDIT）并优先用 medium。"
        )
    return {}


def watched_edit(target, config, windows):
    extensions = config["watched_extensions"]
    if windows:
        extensions = [extension.casefold() for extension in extensions]
    prefixes = [normalize_path(prefix, windows) for prefix in config["ignore_path_prefixes"]]
    return bool(target) and posixpath.splitext(target)[1] in extensions and not any(
        is_within(target, prefix) for prefix in prefixes
    )


def update_cycles(cycles, name, key):
    if name == "run_command":
        changed = False
        for cycle in cycles.values():
            if cycle["pending_run"]:
                cycle["runs_after_edit"] += 1
                cycle["pending_run"] = False
                changed = True
        return changed
    if name in EDIT_TOOLS and key:
        cycle = cycles.setdefault(key, {"edits": 0, "runs_after_edit": 0, "pending_run": False})
        cycle["edits"] += 1
        cycle["pending_run"] = True
        return True
    return False


def pre_tool(state, basename_cycles, config, locks, target, root, windows, anchors):
    reviewed = state["reviewed_lock_keys"] if config["lock_unlock_mode"] != "manual_only" else {}
    for key, lock in locks.items():
        normalized = relative_path(key, root, root, windows)
        matches_basename = "/" not in key.replace("\\", "/") and normalized == posixpath.basename(target)
        matches_suffix = target.endswith("/" + normalized)
        if (normalized == target or matches_basename or matches_suffix) and reviewed.get(key) != lock["locked_at"]:
            return {
                "decision": "deny",
                "reason": (
                    f"L2 平台期锁定 {target}：{lock['reason']}。"
                    '请派发只读 invoke_subagent(TypeName="research") 做零上下文对抗审查。'
                    "若审查后决定切换路线，请清理对应锁条目。"
                ),
            }
    basename = posixpath.basename(target)
    limit = config["thresholds"]["max_cross_relay_patch_cycles"]
    if limit > 0 and watched_edit(target, config, windows) and basename_cycles.get(basename, {}).get("runs_after_edit", 0) >= limit:
        return {
            "decision": "deny",
            "reason": f"{basename} 已达到跨接力编辑并运行的上限。"
                      '请派发只读 invoke_subagent(TypeName="research") 做零上下文对抗审查。',
        }
    if state["patch_cycles"].get(target, {}).get("runs_after_edit", 0) >= (
        config["thresholds"]["max_patch_cycles_without_anchor"]
    ):
        return {
            "decision": "deny",
            "reason": f"{target} 已达到连续编辑并运行的上限。"
                      f"请用 read_file 回读任一锚点文档后自动解锁：{anchors}。",
        }
    return fallback("PreToolUse")


def post_tool(state, config, name, target, anchor_paths, locks, now, research_review, edit_key, cmd=None):
    if name == "read_file" and target in anchor_paths:
        state.update(steps_since_anchor=0, patch_cycles={}, last_anchor_read_ts=now)
    elif name == "invoke_subagent":
        state["steps_since_anchor"] = 0
        if research_review and config["lock_unlock_mode"] != "manual_only":
            state["reviewed_lock_keys"].update({key: lock["locked_at"] for key, lock in locks.items()})
            state["subagent_reviewed_at"] = now
    elif name in EDIT_TOOLS or name == "run_command":
        state["steps_since_anchor"] += 1
        state["total_steps"] += 1
        update_cycles(state["patch_cycles"], name, edit_key)
        if name == "run_command":
            if is_readonly_codex_audit(cmd):
                last_ts = float(state.get("readonly_audit_last_ts", 0.0) or 0.0)
                if last_ts > 0 and now - last_ts > AUDIT_STREAK_TTL_SECONDS:
                    state["readonly_audit_streak"] = 0
                    state["last_readonly_audit_warn_streak"] = 0
                state["readonly_audit_streak"] = int(state.get("readonly_audit_streak", 0) or 0) + 1
                state["readonly_audit_last_ts"] = now
            elif resets_readonly_audit_streak(cmd):
                state["readonly_audit_streak"] = 0
                state["last_readonly_audit_warn_streak"] = 0
    else:
        return False
    return True


def run_hook(payload, *, state_root=None, brain_root=None, now=None, event_hint=None):
    """Handle a decoded payload, with injectable storage roots and clock."""
    event = event_hint
    try:
        event = payload.get("hookEventName", event_hint)
        if event not in EVENTS:
            return {}
        cid = payload.get("conversationId") or payload.get("sessionId")
        if not re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", cid) or cid in (".", ".."):
            return fallback(event)
        workspace, workdir = workspace_for(payload)
        windows = os.name == "nt"
        root = normalize_path(workspace.as_posix(), windows)
        cwd = normalize_path(workdir.as_posix(), windows)
        tool = payload.get("toolCall", {})
        name = tool.get("name")
        if event == "PreToolUse" and name not in EDIT_TOOLS:
            return fallback(event)
        if event == "PostToolUse" and name not in POST_TOOLS:
            return {}

        config = DEFAULTS | read_object(workspace / ".agents" / "DRIFT_GUARD.json")
        config["thresholds"] = DEFAULTS["thresholds"] | config["thresholds"]
        anchor_docs = config.get("anchor_docs", [doc for doc in ANCHORS if (workspace / doc).is_file()])
        anchor_paths = {relative_path(doc, root, root, windows) for doc in anchor_docs}
        anchors = ", ".join(doc.replace("\\", "/") for doc in anchor_docs) or "未配置锚点文档"

        state_root = Path(state_root or os.getenv("DRIFT_GUARD_STATE_ROOT")
                          or "~/.gemini/config/drift_guard_state").expanduser()
        workspace_key = hashlib.sha256(root.encode("utf-8")).hexdigest()[:24]
        state_path = state_root / f"{workspace_key}-{cid}.json"
        workspace_state_path = state_root / f"{workspace_key}-workspace.json"
        if state_path == workspace_state_path or (windows and cid.casefold() == "workspace"):
            state_path = state_root / "sessions" / state_path.name
        saved = read_object(state_path)
        state = STATE_DEFAULTS | {"patch_cycles": {}, "reviewed_lock_keys": {}} | saved
        state["total_steps"] = saved.get("total_steps", state["steps_since_anchor"])
        now = time.time() if now is None else now
        if event == "PreInvocation":
            brain_root = Path(brain_root or os.getenv("DRIFT_GUARD_BRAIN_ROOT")
                              or "~/.gemini/antigravity/brain").expanduser()
            relay_info = relay_context(workspace, cid, config)
            slow_info = slow_run_streak(workspace, config["thresholds"], now)
            result = invocation(state, config["thresholds"], anchors, context_tokens(brain_root, cid), now, relay_info, slow_info)
            if result:
                save_state(state_path, state)
            return result

        target = tool_path(tool, root, cwd, windows) if name in (*EDIT_TOOLS, "read_file") else None
        if event == "PreToolUse" and not target:
            return fallback(event)
        research_review = name == "invoke_subagent" and str(tool.get("args", {}).get("TypeName", "")).casefold() == "research"
        locks = {}
        if event == "PreToolUse" or (research_review and config["lock_unlock_mode"] != "manual_only"):
            locks = read_object(workspace / ".agents" / ".gate_lock.json").get("locks", {})
        workspace_state = {"basename_cycles": {}} | read_object(workspace_state_path)
        basename_cycles = workspace_state["basename_cycles"]
        if event == "PreToolUse":
            return pre_tool(state, basename_cycles, config, locks, target, root, windows, anchors)
        edit_key = target if name in EDIT_TOOLS and watched_edit(target, config, windows) else None
        basename = posixpath.basename(edit_key) if edit_key else None
        if research_review and basename_cycles:
            basename_cycles.clear()
            save_state(workspace_state_path, workspace_state)
        elif config["thresholds"]["max_cross_relay_patch_cycles"] > 0 and update_cycles(basename_cycles, name, basename):
            save_state(workspace_state_path, workspace_state)
        cmd = tool.get("args", {}).get("CommandLine") if name == "run_command" else None
        if post_tool(state, config, name, target, anchor_paths, locks, now, research_review, edit_key, cmd=cmd):
            save_state(state_path, state)
        return {}
    except Exception:
        return fallback(event if event in EVENTS else event_hint)


def main():
    event_hint = sys.argv[1] if len(sys.argv) > 1 and sys.argv[1] in EVENTS else None
    try:
        payload = json.loads(sys.stdin.buffer.read().decode("utf-8-sig"))
        result = run_hook(payload, event_hint=event_hint)
    except Exception:
        result = fallback(event_hint)
    sys.stdout.write(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
