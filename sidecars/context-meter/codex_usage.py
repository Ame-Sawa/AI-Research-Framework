"""Pure-stdlib Codex CLI usage discovery & rollout parser for AGY Context Meter."""
from __future__ import annotations

import json, os, re, time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

_UUID = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
_UUID_EXACT_RE = re.compile(rf"^{_UUID}$", re.I)
ID_RE = re.compile(r"^[0-9a-f-]{8,}$", re.I)
V1_RE = re.compile(r"^v1/[A-Za-z0-9_-]{1,64}/[A-Za-z0-9][A-Za-z0-9_.@-]{0,127}/[A-Za-z0-9][A-Za-z0-9_-]{0,127}$")
_SESSION_ID_LINE_RE = re.compile(rf"^\s*(?:\d+:\s*)?session id:\s*({_UUID})\s*$", re.I)
_HDR_LINE_RE = re.compile(
    r"^\s*(?:\d+:\s*)?(?:workdir:|model:|provider:|approval:|sandbox:|reasoning effort:|reasoning summaries:|openai codex\b|-{4,}\s*$)",
    re.I,
)
_LINE_NUM_PREFIX_RE = re.compile(r"^\s*\d+:\s*")
_TASK_STEP_RE = re.compile(r"task-(\d+)\.log$", re.I)
_ROLLOUT_ID_RE = re.compile(rf"rollout-.*-({_UUID})\.jsonl$", re.I)
_WS_RE = re.compile(r"\s+")
_SYS_INJECT = ("<INSTRUCTIONS>", "<environment_context>", "<permissions instructions>")
_PRICING_RULES: list[tuple[re.Pattern[str], dict[str, Any], bool]] = [
    (re.compile(r"^gpt-5(?:\.\d+)?-nano(?:$|[-_])"), {"known": True, "label": "GPT-5 nano (参考)", "input": 0.05, "output": 0.40, "cache": 0.005}, False),
    (re.compile(r"^gpt-5(?:\.\d+)?-mini(?:$|[-_])"), {"known": True, "label": "GPT-5 mini (参考)", "input": 0.25, "output": 2.00, "cache": 0.025}, False),
    (re.compile(r"^gpt-5\.2(?:$|[-_])"), {"known": True, "label": "GPT-5.2 (参考)", "input": 1.75, "output": 14.0, "cache": 0.175}, True),
    (re.compile(r"^gpt-5\.1(?:$|[-_])"), {"known": True, "label": "GPT-5.1 (参考)", "input": 1.25, "output": 10.0, "cache": 0.125}, True),
    (re.compile(r"^gpt-5(?:$|-(?:codex|chat|preview|\d{4}))"), {"known": True, "label": "GPT-5 (参考)", "input": 1.25, "output": 10.0, "cache": 0.125}, True),
    (re.compile(r"^o4-mini(?:$|[-_])"), {"known": True, "label": "o4-mini (参考)", "input": 1.10, "output": 4.40, "cache": 0.275}, False),
    (re.compile(r"^o3-mini(?:$|[-_])"), {"known": True, "label": "o3-mini (参考)", "input": 1.10, "output": 4.40, "cache": 0.55}, False),
    (re.compile(r"^o3(?:$|[-_])"), {"known": True, "label": "o3 (参考)", "input": 2.00, "output": 8.00, "cache": 0.50}, True),
    (re.compile(r"^gpt-4\.1-mini(?:$|[-_])"), {"known": True, "label": "GPT-4.1 mini (参考)", "input": 0.40, "output": 1.60, "cache": 0.10}, False),
    (re.compile(r"^gpt-4\.1(?:$|[-_])"), {"known": True, "label": "GPT-4.1 (参考)", "input": 2.00, "output": 8.00, "cache": 0.50}, True),
]
_MINI_NANO_RE = re.compile(r"[-_](?:mini|nano)(?:$|[-_])")
_UNKNOWN_PRICING = {"known": False, "label": "订阅/无公开单价", "input": None, "output": None, "cache": None}

_file_discover_cache: dict[str, tuple[int, int, Any]] = {}
_transcript_cache: dict[str, tuple[int, int, Any]] = {}
_meta_cache: dict[str, tuple[int, int, Any]] = {}
_rollout_cache: dict[str, tuple[int, int, Any]] = {}
_index: dict[str, Any] = {"ts": 0.0, "files": {}, "children": {}, "meta": {}}


def is_valid_conv_id(conv_id: Any) -> bool:
    return isinstance(conv_id, str) and bool(ID_RE.match(conv_id) or V1_RE.match(conv_id))


def safe_conv_dir(brain_root: Path, conv_id: str) -> Path | None:
    if not is_valid_conv_id(conv_id):
        return None
    try:
        root = brain_root.resolve()
        target = brain_root.joinpath(*conv_id.split("/")).resolve()
        if target == root or not target.is_relative_to(root):
            return None
        return target
    except (OSError, ValueError):
        return None


def empty_codex_summary() -> dict[str, Any]:
    tok_keys = ("inputTokens", "cachedInputTokens", "totalPromptTokens", "outputTokens", "reasoningTokens")
    return {
        "sessionCount": 0, "subagentCount": 0, "runningCount": 0, "totalCalls": 0,
        "totals": {k: 0 for k in (*tok_keys, "peakContextTokens", "pricedSessionCount", "unpricedSessionCount")}
        | {"overallCacheHitPct": 0.0, "knownCostUsd": 0.0, "knownCacheSavedUsd": 0.0},
        "byModel": [], "sessions": [],
    }


def _to_int(v: Any) -> int:
    if isinstance(v, bool) or v is None: return 0
    if isinstance(v, (int, float)): return int(v)
    try: return int(str(v).strip())
    except ValueError: return 0


def _cached(cache: dict[str, tuple[int, int, Any]], path: Path, loader: Callable[[Path, os.stat_result], Any], limit: int = 256) -> Any:
    try: st = path.stat()
    except OSError: return None
    key, hit = str(path), cache.get(str(path))
    if hit and hit[0] == st.st_mtime_ns and hit[1] == st.st_size: return hit[2]
    val = loader(path, st)
    if val is not None:
        if len(cache) >= limit: cache.pop(next(iter(cache)))
        cache[key] = (st.st_mtime_ns, st.st_size, val)
    return val


def resolve_codex_pricing(model: str) -> dict[str, Any]:
    m = (model or "").strip().lower()
    if not m:
        return dict(_UNKNOWN_PRICING)
    has_small = bool(_MINI_NANO_RE.search(m))
    for pat, rate, exclude_small in _PRICING_RULES:
        if exclude_small and has_small:
            continue
        if pat.match(m):
            return dict(rate)
    return dict(_UNKNOWN_PRICING)


def _fallback_ctx_window(model: str) -> int:
    m = (model or "").lower()
    return 258400 if ("gpt-6" in m or "codex" in m) else (272000 if "gpt-5" in m else (200000 if ("o3" in m or "o4" in m) else 256000))


def _extract_ids(text: str) -> list[str]:
    if not text:
        return []
    found: list[str] = []
    seen: set[str] = set()
    lines = text.splitlines()
    n = len(lines)
    for idx, line in enumerate(lines):
        if m := _SESSION_ID_LINE_RE.match(line):
            hdr_hits = 0
            for j in range(max(0, idx - 12), min(n, idx + 7)):
                if j != idx and _HDR_LINE_RE.match(lines[j]):
                    hdr_hits += 1
                    if hdr_hits >= 2:
                        break
            if hdr_hits >= 2 and (sid := m.group(1).lower()) not in seen:
                seen.add(sid)
                found.append(sid)
        if '"thread.started"' in line and '"thread_id"' in line:
            cleaned = _LINE_NUM_PREFIX_RE.sub("", line).strip()
            try:
                obj = json.loads(cleaned)
            except json.JSONDecodeError:
                continue
            if (
                isinstance(obj, dict)
                and obj.get("type") == "thread.started"
                and isinstance(tid := obj.get("thread_id"), str)
                and _UUID_EXACT_RE.match(tid)
                and (sid := tid.lower()) not in seen
            ):
                seen.add(sid)
                found.append(sid)
    return found


def _collect_strings(val: Any, out: list[str]) -> None:
    if isinstance(val, str):
        if len(val) >= 36:
            out.append(val)
    elif isinstance(val, list):
        for x in val:
            _collect_strings(x, out)
    elif isinstance(val, dict):
        for v in val.values():
            _collect_strings(v, out)


def _load_task_ids(p: Path, _st: os.stat_result) -> list[str] | None:
    try:
        with p.open("rb") as f:
            return _extract_ids(f.read(8192).decode("utf-8", errors="ignore"))
    except OSError:
        return None


def _load_transcript_ids(p: Path, _st: os.stat_result) -> list[tuple[str, int | None]] | None:
    pairs: list[tuple[str, int | None]] = []
    try:
        with p.open("r", encoding="utf-8", errors="ignore") as f:
            for line in f:
                low = line.lower()
                if ('"system_message"' not in low and '"generic"' not in low) or ("session id:" not in low and "thread.started" not in low):
                    continue
                try:
                    obj = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if obj.get("type") in ("SYSTEM_MESSAGE", "GENERIC"):
                    step = obj.get("step_index") if isinstance(obj.get("step_index"), int) else None
                    strs: list[str] = []
                    _collect_strings(obj, strs)
                    seen_line: set[str] = set()
                    for s in strs:
                        for sid in _extract_ids(s):
                            if sid not in seen_line:
                                seen_line.add(sid)
                                pairs.append((sid, step))
    except OSError:
        return None
    return pairs


def _discover_in_conv(conv_dir: Path, role: str, out: dict[str, dict[str, Any]]) -> None:
    if not (sys_dir := conv_dir / ".system_generated").is_dir():
        return

    def _rec(sid: str, step: int | None) -> None:
        cur = out.get(sid)
        if cur is None:
            out[sid] = {"agyStep": step, "agySubagentRole": role}
            return
        if step is not None and (cur["agyStep"] is None or step < cur["agyStep"]):
            cur["agyStep"] = step
        if role and not cur["agySubagentRole"]:
            cur["agySubagentRole"] = role

    if (tasks_dir := sys_dir / "tasks").is_dir():
        for p in tasks_dir.glob("*.log"):
            step = int(sm.group(1)) if (sm := _TASK_STEP_RE.search(p.name)) else None
            for sid in _cached(_file_discover_cache, p, _load_task_ids, 1024) or ():
                _rec(sid, step)
    for sid, step in _cached(_transcript_cache, sys_dir / "logs" / "transcript.jsonl", _load_transcript_ids, 128) or ():
        _rec(sid, step)


def _discover_roots(brain_root: Path, conv_id: str) -> dict[str, dict[str, Any]]:
    if not is_valid_conv_id(conv_id):
        return {}
    roots: dict[str, dict[str, Any]] = {}
    visited_convs: set[str] = set()

    def _walk_conv(cid: str, role: str, depth: int) -> None:
        if depth > 6 or cid in visited_convs:
            return
        cdir = safe_conv_dir(brain_root, cid)
        if cdir is None or not cdir.is_dir():
            return
        visited_convs.add(cid)
        _discover_in_conv(cdir, role, roots)
        sdir = cdir / ".system_generated" / "subagents"
        if not sdir.is_dir():
            return
        for p in sdir.glob("*.json"):
            try:
                obj = json.loads(p.read_text(encoding="utf-8", errors="ignore"))
            except (OSError, json.JSONDecodeError):
                continue
            scid = obj.get("conversationId")
            if isinstance(scid, str) and is_valid_conv_id(scid) and scid not in visited_convs:
                desc = obj.get("subagentDescriptor") if isinstance(obj.get("subagentDescriptor"), dict) else {}
                srole = str(desc.get("role") or desc.get("typeName") or role or "")
                _walk_conv(scid, srole, depth + 1)

    _walk_conv(conv_id, "", 0)
    return roots


def _load_meta(path: Path, _st: os.stat_result) -> dict[str, Any]:
    info = {"parent": "", "depth": 0, "nickname": "", "path": ""}
    try:
        with path.open("r", encoding="utf-8", errors="ignore") as f: obj = json.loads(f.readline() or "{}")
        if obj.get("type") == "session_meta" and isinstance(pl := obj.get("payload"), dict):
            src = pl.get("source") if isinstance(pl.get("source"), dict) else {}
            sub = src.get("subagent") if isinstance(src.get("subagent"), dict) else {}
            ts = sub.get("thread_spawn") if isinstance(sub.get("thread_spawn"), dict) else {}
            info = {
                "parent": str(ts.get("parent_thread_id") or pl.get("parent_thread_id") or "").lower(),
                "depth": _to_int(ts.get("depth")),
                "nickname": str(ts.get("agent_nickname") or pl.get("agent_nickname") or pl.get("subagent_nickname") or ""),
                "path": str(ts.get("agent_path") or pl.get("agent_path") or pl.get("subagent_path") or ""),
            }
    except (OSError, json.JSONDecodeError, ValueError, TypeError): pass
    return info


def _refresh_index(needed: set[str]) -> None:
    now = time.monotonic()
    elapsed = now - _index["ts"]
    if elapsed < 5.0 and not (any(sid not in _index["files"] for sid in needed) and elapsed > 0.5):
        return
    by_sid: dict[str, Path] = {}
    home = Path(os.environ.get("CODEX_HOME") or (Path.home() / ".codex"))
    for sub in ("sessions", "archived_sessions"):
        if not (root := home / sub).is_dir():
            continue
        for dp, _, fns in os.walk(root):
            for fn in fns:
                if fn.endswith(".jsonl") and (m := _ROLLOUT_ID_RE.search(fn)):
                    sid = m.group(1).lower()
                    if sid not in by_sid:
                        by_sid[sid] = Path(dp) / fn
    meta_map: dict[str, dict[str, Any]] = {}
    children: dict[str, list[str]] = {}
    for sid, p in by_sid.items():
        meta = _cached(_meta_cache, p, _load_meta, 1024) or {"parent": "", "depth": 0, "nickname": "", "path": ""}
        meta_map[sid] = meta
        if parent := meta["parent"]:
            arr = children.setdefault(parent, [])
            if sid not in arr:
                arr.append(sid)
    _index.update({"ts": now, "files": by_sid, "children": children, "meta": meta_map})


def _user_title(content: Any) -> str:
    text = content if isinstance(content, str) else "\n".join(
        c.get("text", "") if isinstance(c, dict) else (c if isinstance(c, str) else "") for c in content
    ) if isinstance(content, list) else ""
    if not text or any(mk in text for mk in _SYS_INJECT) or text.lstrip().startswith("# AGENTS.md"): return ""
    for line in text.splitlines():
        if s := _WS_RE.sub(" ", line.lstrip("# \t")).strip(): return (s[:63] + "…") if len(s) > 64 else s
    return ""


def _load_rollout(p: Path, st: os.stat_result) -> dict[str, Any] | None:
    file_sid = m.group(1).lower() if (m := _ROLLOUT_ID_RE.search(p.name)) else ""
    started_at = updated_at = model = effort = title = last_turn_id = ""
    ctx_win = calls = prev_total = prev_prompt = prev_cached = prev_output = last_ctx = peak_ctx = 0
    turn_open = has_lifecycle = False
    all_priced, any_priced = True, False
    acc_cost = acc_saved = 0.0
    priced_labels: set[str] = set()
    latest_tot: dict[str, Any] = {}
    try:
        with p.open("r", encoding="utf-8", errors="ignore") as f:
            for line in f:
                if not line.strip():
                    continue
                try:
                    obj = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(ts := obj.get("timestamp"), str) and ts:
                    updated_at = ts
                typ, pl = obj.get("type"), obj.get("payload")
                if not isinstance(pl, dict):
                    continue
                if typ == "session_meta":
                    pl_sid = str(pl.get("id") or pl.get("session_id") or "").lower()
                    if not started_at or (file_sid and pl_sid == file_sid):
                        if new_ts := str(pl.get("timestamp") or ts or ""):
                            started_at = new_ts
                        if cw := _to_int(pl.get("context_window")):
                            ctx_win = cw
                elif typ == "turn_context":
                    if pl.get("model"):
                        model = str(pl["model"])
                    if pl.get("effort"):
                        effort = str(pl["effort"])
                    if (tid := str(pl.get("turn_id") or "")) and tid != last_turn_id:
                        last_turn_id = tid
                        turn_open = True
                        has_lifecycle = True
                elif typ == "response_item" and not title and pl.get("role") == "user":
                    title = _user_title(pl.get("content"))
                elif typ == "event_msg":
                    pt = pl.get("type")
                    if pt == "token_count" and isinstance(info := pl.get("info"), dict):
                        tot, last = info.get("total_token_usage") or {}, info.get("last_token_usage") or {}
                        cur_prompt = _to_int(tot.get("input_tokens"))
                        cur_cached = _to_int(tot.get("cached_input_tokens"))
                        cur_output = _to_int(tot.get("output_tokens"))
                        cur_total = _to_int(tot.get("total_tokens")) or (cur_prompt + cur_output)
                        if cur_total > prev_total:
                            calls += 1
                            d_prompt = max(0, cur_prompt - prev_prompt)
                            d_cached = max(0, cur_cached - prev_cached)
                            d_uncached = max(0, d_prompt - d_cached)
                            d_output = max(0, cur_output - prev_output)
                            prev_total = cur_total
                            prev_prompt = max(prev_prompt, cur_prompt)
                            prev_cached = max(prev_cached, cur_cached)
                            prev_output = max(prev_output, cur_output)
                            pr_step = resolve_codex_pricing(model)
                            if pr_step["known"]:
                                any_priced = True
                                acc_cost += (
                                    (d_uncached / 1e6) * pr_step["input"]
                                    + (d_cached / 1e6) * pr_step["cache"]
                                    + (d_output / 1e6) * pr_step["output"]
                                )
                                acc_saved += (d_cached / 1e6) * max(0.0, pr_step["input"] - pr_step["cache"])
                                priced_labels.add(pr_step["label"])
                            else:
                                all_priced = False
                        if (lc := _to_int(last.get("input_tokens"))) > 0:
                            last_ctx, peak_ctx = lc, max(peak_ctx, lc)
                        ctx_win = _to_int(info.get("model_context_window")) or ctx_win
                        latest_tot = tot
                    elif pt in ("task_started", "turn_started"):
                        turn_open = True
                        has_lifecycle = True
                    elif pt in ("task_complete", "turn_aborted"):
                        turn_open = False
                        has_lifecycle = True
    except OSError:
        return None
    updated_at = updated_at or datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).isoformat().replace("+00:00", "Z")
    try:
        dur = max(0, round((datetime.fromisoformat(updated_at.replace("Z", "+00:00")) - datetime.fromisoformat(started_at.replace("Z", "+00:00"))).total_seconds())) if started_at else 0
    except ValueError:
        dur = 0
    tot_p, cached = _to_int(latest_tot.get("input_tokens")), _to_int(latest_tot.get("cached_input_tokens"))
    in_tok, out_tok, reas_tok = max(0, tot_p - cached), _to_int(latest_tot.get("output_tokens")), _to_int(latest_tot.get("reasoning_output_tokens"))
    if calls == 0:
        pr = resolve_codex_pricing(model)
        pricing_known = bool(pr["known"])
        pricing_label = pr["label"]
        cost = 0.0 if pricing_known else None
        saved = 0.0 if pricing_known else None
    elif all_priced:
        pricing_known = True
        pricing_label = "多模型逐轮计价" if len(priced_labels) > 1 else (next(iter(priced_labels)) if priced_labels else resolve_codex_pricing(model)["label"])
        cost = acc_cost
        saved = acc_saved
    else:
        pricing_known = False
        pricing_label = "含无公开单价模型" if any_priced else "订阅/无公开单价"
        cost = None
        saved = None
    return {
        "title": title, "model": model, "effort": effort, "startedAt": started_at, "updatedAt": updated_at,
        "durationSec": dur, "calls": calls, "inputTokens": in_tok, "cachedInputTokens": cached, "totalPromptTokens": tot_p,
        "outputTokens": out_tok, "reasoningTokens": reas_tok, "lastContextTokens": last_ctx, "peakContextTokens": peak_ctx,
        "contextWindow": ctx_win or _fallback_ctx_window(model), "cacheHitPct": (cached / tot_p * 100.0) if tot_p > 0 else 0.0,
        "pricingKnown": pricing_known, "pricingLabel": pricing_label, "costUsd": cost, "cacheSavedUsd": saved,
        "_turn_open": turn_open, "_has_lifecycle": has_lifecycle, "_mtime": st.st_mtime,
    }


def analyze_codex_for_conversation(brain_root: Path, conv_id: str) -> dict[str, Any]:
    tok_keys = ("inputTokens", "cachedInputTokens", "totalPromptTokens", "outputTokens", "reasoningTokens")
    empty = empty_codex_summary()
    if not (roots_map := _discover_roots(brain_root, conv_id)):
        return empty
    _refresh_index(set(roots_map))
    files, children_map, meta_map = _index["files"], _index["children"], _index["meta"]

    included_set: set[str] = {sid for sid in roots_map if sid in files}
    expand_q = list(included_set)
    while expand_q:
        pid = expand_q.pop(0)
        for cid in children_map.get(pid, []):
            if cid in files and cid not in included_set:
                included_set.add(cid)
                expand_q.append(cid)
    if not included_set:
        return empty

    def _has_ancestor_in(sid: str, target_set: set[str]) -> bool:
        seen_anc = {sid}
        cur = meta_map.get(sid, {}).get("parent", "")
        while cur and cur not in seen_anc:
            if cur in target_set:
                return True
            seen_anc.add(cur)
            cur = meta_map.get(cur, {}).get("parent", "")
        return False

    root_ids = [sid for sid in included_set if not _has_ancestor_in(sid, included_set)]
    nodes: dict[str, dict[str, Any]] = {}
    tree_ch: dict[str, list[str]] = {}
    visited: set[str] = set()
    now_ts = time.time()
    queue: list[tuple[str, str, int, int | None, str]] = [
        (sid, "", 0, roots_map.get(sid, {}).get("agyStep"), roots_map.get(sid, {}).get("agySubagentRole", ""))
        for sid in root_ids
    ]
    while queue:
        sid, pid, depth, astep, arole = queue.pop(0)
        if sid in visited or sid not in files or not (base := _cached(_rollout_cache, files[sid], _load_rollout, 1024)):
            continue
        visited.add(sid)
        rec = dict(base)
        turn_open = bool(rec.pop("_turn_open"))
        has_lifecycle = bool(rec.pop("_has_lifecycle"))
        mtime = float(rec.pop("_mtime"))
        is_recent = (now_ts - mtime) <= 90.0
        if has_lifecycle:
            status = "running" if (turn_open and is_recent) else ("completed" if rec["calls"] > 0 else "empty")
        else:
            status = "running" if is_recent else ("completed" if rec["calls"] > 0 else "empty")
        meta = meta_map.get(sid, {})
        nick, spath = meta.get("nickname", ""), meta.get("path", "")
        rec.update({
            "sessionId": sid, "parentSessionId": pid or None, "depth": depth, "agyStep": astep, "agySubagentRole": arole,
            "subagentNickname": nick, "subagentPath": spath,
            "title": rec["title"] or ((f"{nick} ({spath})" if spath else nick) if nick else f"Codex {sid[:8]}"),
            "status": status,
        })
        nodes[sid] = rec
        if pid:
            tree_ch.setdefault(pid, []).append(sid)
        for cid in children_map.get(sid, []):
            if cid not in visited and cid in files:
                cinfo = roots_map.get(cid, {})
                cstep = cinfo.get("agyStep") if cinfo.get("agyStep") is not None else astep
                crole = cinfo.get("agySubagentRole") or arole
                cd = meta_map.get(cid, {}).get("depth", 0)
                queue.append((cid, sid, cd if cd > 0 else depth + 1, cstep, crole))
    if not nodes:
        return empty
    sessions: list[dict[str, Any]] = []

    def _dfs(sid: str) -> None:
        sessions.append(nodes[sid])
        for cid in sorted(tree_ch.get(sid, []), key=lambda c: (nodes[c]["startedAt"], c)):
            _dfs(cid)

    for rsid in sorted((s for s in root_ids if s in nodes), key=lambda s: (nodes[s]["startedAt"], s), reverse=True):
        _dfs(rsid)
    t, mmap, roots_n, subs_n, running, calls = dict(empty["totals"]), {}, 0, 0, 0, 0
    for s in sessions:
        is_sub = s["depth"] > 0
        subs_n, roots_n, running, calls = subs_n + int(is_sub), roots_n + int(not is_sub), running + int(s["status"] == "running"), calls + s["calls"]
        t["peakContextTokens"] = max(t["peakContextTokens"], s["peakContextTokens"])
        for k in tok_keys:
            t[k] += s[k]
        t["pricedSessionCount" if s["pricingKnown"] else "unpricedSessionCount"] += 1
        if s["pricingKnown"]:
            t["knownCostUsd"] += s["costUsd"] or 0.0
            t["knownCacheSavedUsd"] += s["cacheSavedUsd"] or 0.0
        mk = (s["model"] or "(unknown)", s["effort"] or "")
        agg = mmap.setdefault(mk, {
            "model": mk[0], "effort": mk[1], "sessions": 0, "subagents": 0, "calls": 0, "cacheHitPct": 0.0,
            "pricingKnown": s["pricingKnown"], "pricingLabel": s["pricingLabel"], "costUsd": 0.0 if s["pricingKnown"] else None,
            **{k: 0 for k in tok_keys},
        })
        agg["subagents" if is_sub else "sessions"] += 1
        agg["calls"] += s["calls"]
        for k in tok_keys:
            agg[k] += s[k]
        if not s["pricingKnown"]:
            agg["pricingKnown"] = False
            agg["costUsd"] = None
            agg["pricingLabel"] = s["pricingLabel"]
        elif agg["pricingKnown"] and s["costUsd"] is not None:
            agg["costUsd"] = (agg["costUsd"] or 0.0) + s["costUsd"]
    t["overallCacheHitPct"] = (t["cachedInputTokens"] / t["totalPromptTokens"] * 100.0) if t["totalPromptTokens"] > 0 else 0.0
    by_model = sorted(mmap.values(), key=lambda x: x["totalPromptTokens"], reverse=True)
    for m in by_model:
        m["cacheHitPct"] = (m["cachedInputTokens"] / m["totalPromptTokens"] * 100.0) if m["totalPromptTokens"] > 0 else 0.0
    return {"sessionCount": roots_n, "subagentCount": subs_n, "runningCount": running, "totalCalls": calls, "totals": t, "byModel": by_model, "sessions": sessions}
