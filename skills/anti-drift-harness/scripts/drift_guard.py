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
    "total_steps": 0,
}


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


def invocation(state, thresholds, anchors, tokens, now):
    steps = state["total_steps"]
    if tokens >= thresholds["context_tokens_critical"]:
        if (now - state["last_critical_warn_ts"] >= 180
                or steps - state["last_critical_warn_step"] >= 5):
            state["last_critical_warn_ts"] = now
            state["last_critical_warn_step"] = steps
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
    return {}


def pre_tool(state, config, locks, target, root, windows, anchors):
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
    if state["patch_cycles"].get(target, {}).get("runs_after_edit", 0) >= (
        config["thresholds"]["max_patch_cycles_without_anchor"]
    ):
        return {
            "decision": "deny",
            "reason": f"{target} 已达到连续编辑并运行的上限。"
                      f"请用 read_file 回读任一锚点文档后自动解锁：{anchors}。",
        }
    return fallback("PreToolUse")


def post_tool(state, config, name, target, anchor_paths, locks, now, windows):
    if name == "read_file" and target in anchor_paths:
        state.update(steps_since_anchor=0, patch_cycles={}, last_anchor_read_ts=now)
    elif name == "invoke_subagent":
        state["steps_since_anchor"] = 0
        if config["lock_unlock_mode"] != "manual_only":
            state["reviewed_lock_keys"].update({key: lock["locked_at"] for key, lock in locks.items()})
            state["subagent_reviewed_at"] = now
    elif name in EDIT_TOOLS or name == "run_command":
        state["steps_since_anchor"] += 1
        state["total_steps"] += 1
        if name == "run_command":
            for cycle in state["patch_cycles"].values():
                if cycle["pending_run"]:
                    cycle["runs_after_edit"] += 1
                    cycle["pending_run"] = False
        elif target:
            extensions = config["watched_extensions"]
            if windows:
                extensions = [extension.casefold() for extension in extensions]
            prefixes = [normalize_path(prefix, windows) for prefix in config["ignore_path_prefixes"]]
            if posixpath.splitext(target)[1] in extensions and not any(
                is_within(target, prefix) for prefix in prefixes
            ):
                cycle = state["patch_cycles"].setdefault(
                    target, {"edits": 0, "runs_after_edit": 0, "pending_run": False}
                )
                cycle["edits"] += 1
                cycle["pending_run"] = True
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
        saved = read_object(state_path)
        state = STATE_DEFAULTS | {"patch_cycles": {}, "reviewed_lock_keys": {}} | saved
        state["total_steps"] = saved.get("total_steps", state["steps_since_anchor"])
        now = time.time() if now is None else now
        if event == "PreInvocation":
            brain_root = Path(brain_root or os.getenv("DRIFT_GUARD_BRAIN_ROOT")
                              or "~/.gemini/antigravity/brain").expanduser()
            result = invocation(state, config["thresholds"], anchors, context_tokens(brain_root, cid), now)
            if result:
                save_state(state_path, state)
            return result

        target = tool_path(tool, root, cwd, windows) if name in (*EDIT_TOOLS, "read_file") else None
        locks = {}
        if event == "PreToolUse" and not target:
            return fallback(event)
        if event == "PreToolUse" or (name == "invoke_subagent" and config["lock_unlock_mode"] != "manual_only"):
            locks = read_object(workspace / ".agents" / ".gate_lock.json").get("locks", {})
        if event == "PreToolUse":
            return pre_tool(state, config, locks, target, root, windows, anchors)
        if post_tool(state, config, name, target, anchor_paths, locks, now, windows):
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
