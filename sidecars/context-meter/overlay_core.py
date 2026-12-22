"""Pure data/parsing engine for the Context Meter floating overlay (no Qt deps)."""
from __future__ import annotations

import json
import os
import re
import sqlite3
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from codex_usage import (
    ID_RE,
    V1_RE,
    analyze_codex_for_conversation,
    empty_codex_summary,
    is_valid_conv_id,
    safe_conv_dir,
)

USD_TO_CNY = 7.25
_META_RE = re.compile(r"<ADDITIONAL_METADATA>.*?</ADDITIONAL_METADATA>", re.S)
_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")
_ANN_TITLE_RE = re.compile(r'title:\s*"((?:[^"\\]|\\.)*)"')
_ANN_SEC_RE = re.compile(r"last_user_view_time:\s*\{[^}]*seconds:\s*(\d+)")
_ANN_NANO_RE = re.compile(r"last_user_view_time:\s*\{[^}]*nanos:\s*(\d+)")
_parse_cache: dict[str, tuple[int, int, dict[str, Any]]] = {}
_title_cache: dict[str, tuple[int, str]] = {}
_ann_cache: dict[str, tuple[int, str, str, int]] = {}
_subagent_file_cache: dict[str, str] = {}
_subagent_ids_cache: tuple[str, float, set[str]] = ("", 0.0, set())
_SUBAGENT_CACHE_TTL = 30.0
_db_parents_cache: tuple[str, int, set[str]] = ("", 0, set())
_ann_root_resolved: tuple[str, Path] | None = None
_brain_root_resolved: tuple[str, Path] | None = None
_FAST_ANN_CANDIDATES = 60


def app_data_dir() -> Path:
    env_override = os.environ.get("ANTIGRAVITY_SIDECAR_APP_DATA_DIR")
    if env_override and (Path(env_override) / "brain").is_dir():
        return Path(env_override)
    return Path.home() / ".gemini" / "antigravity"


def brain_dir() -> Path:
    return app_data_dir() / "brain"


def annotations_dir() -> Path:
    return app_data_dir() / "annotations"


def _read_annotation_full(conv_id: str, ann_path: Path | None = None) -> tuple[str, str, int]:
    if not is_valid_conv_id(conv_id) or "/" in conv_id:
        return ("", "", 0)
    p = (annotations_dir() / f"{conv_id}.pbtxt") if ann_path is None else ann_path
    try:
        st = p.stat()
    except OSError:
        return ("", "", 0)
    key = str(p)
    hit = _ann_cache.get(key)
    if hit and hit[0] == st.st_mtime_ns:
        return (hit[1], hit[2], hit[3])
    title, full_title, view_ns = "", "", 0
    try:
        txt = p.read_text(encoding="utf-8", errors="ignore")
        tm = _ANN_TITLE_RE.search(txt)
        if tm:
            raw_t = tm.group(1)
            try:
                decoded = bytes(raw_t, "utf-8").decode("unicode_escape").encode("latin1").decode("utf-8")
            except Exception:
                decoded = raw_t
            full_title = decoded.strip()
            title = (full_title[:25] + "…") if len(full_title) > 26 else full_title
        sm = _ANN_SEC_RE.search(txt)
        if sm:
            nm = _ANN_NANO_RE.search(txt)
            view_ns = int(sm.group(1)) * 1_000_000_000 + (int(nm.group(1)) if nm else 0)
    except OSError:
        pass
    if len(_ann_cache) >= 1024:
        _ann_cache.pop(next(iter(_ann_cache)))
    _ann_cache[key] = (st.st_mtime_ns, title, full_title, view_ns)
    return (title, full_title, view_ns)


def _read_annotation(conv_id: str, ann_path: Path | None = None) -> tuple[str, int]:
    title, _full, view_ns = _read_annotation_full(conv_id, ann_path)
    return (title, view_ns)


def _extract_title_candidates(window_title: str) -> list[str]:
    raw = _WS_RE.sub(" ", (window_title or "").strip())
    if not raw or raw.lower() == "antigravity":
        return []
    out: list[str] = []
    def _push(s: str) -> None:
        cleaned = re.sub(r"(?:\.{3}|…)\s*$", "", s).strip().lower()
        if cleaned and cleaned != "antigravity" and cleaned not in out:
            out.append(cleaned)
    _push(raw)
    if " - " in raw:
        _push(raw.rsplit(" - ", 1)[0])
    return out


def _match_title_score(full_title: str, candidates: list[str]) -> tuple[int, int]:
    if not full_title or not candidates:
        return (0, 0)
    ft = _WS_RE.sub(" ", full_title.strip()).lower()
    best = (0, 0)
    for cand in candidates:
        if ft == cand:
            score = (2, len(cand))
        elif len(cand) >= 4 and ft.startswith(cand):
            score = (1, len(cand))
        elif len(ft) >= 4 and cand.startswith(ft):
            score = (1, len(ft))
        else:
            continue
        if score > best:
            best = score
    return best


def default_context_limit(model: str) -> int:
    m = (model or "").lower()
    if "gemini" in m:
        return 1_000_000
    if "claude" in m:
        return 200_000
    if any(k in m for k in ("gpt-5", "gpt-6", "o3", "o4")):
        return 256_000
    return 1_000_000


def resolve_pricing(model: str, context_tokens: int) -> dict[str, Any]:
    m = (model or "").lower()
    if "argon" in m or "carbon" in m:
        return {"label": "Gemini 4 Carbon/Argon", "input": 4.0, "output": 20.0, "cache": 0.2}
    if "neon" in m:
        return {"label": "Gemini 4 Neon", "input": 3.0, "output": 15.0, "cache": 0.15}
    if "hydrogen" in m:
        return {"label": "Gemini 4 Hydrogen", "input": 1.5, "output": 7.5, "cache": 0.075}
    if "flash-lite" in m or "flash_lite" in m or "lite" in m:
        return {"label": "Gemini Flash-Lite", "input": 0.3, "output": 2.5, "cache": 0.03}
    if "flash" in m:
        return {"label": "Gemini Flash", "input": 0.75, "output": 3.75, "cache": 0.075}
    if "pro" in m:
        if context_tokens > 200_000:
            return {"label": "Gemini Pro (>200K)", "input": 4.0, "output": 18.0, "cache": 0.4}
        return {"label": "Gemini Pro (<=200K)", "input": 2.0, "output": 12.0, "cache": 0.2}
    if "claude" in m:
        return {"label": "Claude (参考)", "input": 3.0, "output": 15.0, "cache": 0.3}
    return {"label": "Gemini 默认", "input": 3.0, "output": 15.0, "cache": 0.15}


def _clean_snippet(raw: Any, max_len: int = 24) -> str:
    if isinstance(raw, list):
        parts = [i if isinstance(i, str) else i.get("text", "") for i in raw if isinstance(i, (str, dict))]
        text = " ".join(p for p in parts if isinstance(p, str))
    elif isinstance(raw, str):
        text = raw
    else:
        return ""
    text = _WS_RE.sub(" ", _TAG_RE.sub(" ", _META_RE.sub(" ", text))).strip()
    return (text[: max_len - 1] + "…") if len(text) > max_len else text


def _quick_title(path: Path, mtime_ns: int) -> str:
    key = str(path)
    hit = _title_cache.get(key)
    if hit and hit[0] == mtime_ns:
        return hit[1]
    title = ""
    try:
        with path.open("r", encoding="utf-8", errors="ignore") as f:
            for i, line in enumerate(f):
                if i > 25:
                    break
                if '"USER_INPUT"' not in line:
                    continue
                obj = json.loads(line)
                if obj.get("type") == "USER_INPUT":
                    s = _clean_snippet(obj.get("content", ""), 22)
                    if s and not s.startswith("/"):
                        title = s
                        break
    except (OSError, json.JSONDecodeError):
        pass
    if len(_title_cache) >= 256:
        _title_cache.pop(next(iter(_title_cache)))
    _title_cache[key] = (mtime_ns, title)
    return title


@dataclass
class ConvEntry:
    conv_id: str
    path: Path
    mtime_ns: int
    size: int
    title: str


def _scan_subagents_dir(cdir: Path, ids: set[str]) -> None:
    sdir = cdir / ".system_generated" / "subagents"
    if not sdir.is_dir():
        return
    try:
        for jp in sdir.iterdir():
            if not jp.is_file() or jp.suffix.lower() != ".json":
                continue
            stem = jp.stem
            if stem and is_valid_conv_id(stem):
                ids.add(stem)
            key = str(jp)
            cached = _subagent_file_cache.get(key)
            if cached is not None:
                if cached:
                    ids.add(cached)
                continue
            cid = ""
            try:
                obj = json.loads(jp.read_text(encoding="utf-8", errors="ignore"))
                if isinstance(obj, dict):
                    raw_cid = str(obj.get("conversationId") or "").strip()
                    if raw_cid and is_valid_conv_id(raw_cid):
                        cid = raw_cid
            except (OSError, json.JSONDecodeError):
                cid = ""
            if len(_subagent_file_cache) >= 2048:
                _subagent_file_cache.pop(next(iter(_subagent_file_cache)))
            _subagent_file_cache[key] = cid
            if cid:
                ids.add(cid)
    except OSError:
        return


def _load_db_parent_children() -> set[str]:
    global _db_parents_cache
    db = app_data_dir() / "conversation_summaries.db"
    key = str(db)
    try:
        mtime_ns = db.stat().st_mtime_ns
    except OSError:
        return set()
    if _db_parents_cache[0] == key and _db_parents_cache[1] == mtime_ns:
        return _db_parents_cache[2]
    ids: set[str] = set()
    try:
        conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=0.25)
        try:
            for (cid,) in conn.execute("SELECT conversation_id FROM conversation_parents"):
                if cid and is_valid_conv_id(str(cid)):
                    ids.add(str(cid))
        finally:
            conn.close()
    except sqlite3.Error:
        return _db_parents_cache[2] if _db_parents_cache[0] == key else set()
    _db_parents_cache = (key, mtime_ns, ids)
    return ids


def _collect_subagent_ids() -> set[str]:
    global _subagent_ids_cache
    root = brain_dir()
    root_key = str(root)
    now = time.monotonic()
    cached_root, cached_ts, cached_ids = _subagent_ids_cache
    db_ids = _load_db_parent_children()
    if cached_root == root_key and (now - cached_ts) < _SUBAGENT_CACHE_TTL:
        return cached_ids | db_ids if db_ids else cached_ids

    ids: set[str] = set()
    if root.is_dir():
        try:
            with os.scandir(root) as it:
                for entry in it:
                    if not entry.is_dir():
                        continue
                    if entry.name == "v1":
                        try:
                            for prov in Path(entry.path).iterdir():
                                if not prov.is_dir():
                                    continue
                                for acct in prov.iterdir():
                                    if not acct.is_dir():
                                        continue
                                    for conv in acct.iterdir():
                                        if conv.is_dir():
                                            _scan_subagents_dir(conv, ids)
                        except OSError:
                            continue
                    else:
                        _scan_subagents_dir(Path(entry.path), ids)
        except OSError:
            pass
    _subagent_ids_cache = (root_key, now, ids)
    return ids | db_ids if db_ids else ids


def list_recent_conversations(
    limit: int = 15,
    exclude_subagents: bool = True,
    active_title: str = "",
) -> list[ConvEntry]:
    root = brain_dir()
    if not root.is_dir():
        return []
    subagent_ids = _collect_subagent_ids() if exclude_subagents else set()
    title_cands = _extract_title_candidates(active_title)
    # tuple: (title_rank, title_len, has_view, sort_ns, ann_mtime_ns, trans_mtime_ns, size, cid, tpath, ann_title)
    found: list[tuple[int, int, int, int, int, int, int, str, Path, str]] = []
    seen_ids: set[str] = set()
    has_title_match = False

    def _check_conv(cid: str, cdir: Path, ann_path: Path | None = None, ann_mtime_ns: int = 0) -> None:
        nonlocal has_title_match
        if cid in seen_ids or not is_valid_conv_id(cid):
            return
        if subagent_ids and (cid in subagent_ids or cid.rsplit("/", 1)[-1] in subagent_ids):
            return
        tpath = cdir / ".system_generated" / "logs" / "transcript.jsonl"
        try:
            st = tpath.stat()
        except OSError:
            return
        if st.st_size <= 0:
            return
        ann_title, full_title, view_ns = _read_annotation_full(cid, ann_path)
        has_view = 1 if view_ns > 0 else 0
        # Sort by explicit last_user_view_time first; break ties by annotation mtime
        # (Antigravity stamps identical view_ns on the left & entered tabs during switch)
        # before falling back to transcript mtime.
        sort_ns = view_ns if view_ns > 0 else max(ann_mtime_ns, st.st_mtime_ns)
        t_rank, t_len = _match_title_score(full_title, title_cands)
        if t_rank > 0:
            has_title_match = True
        seen_ids.add(cid)
        found.append((t_rank, t_len, has_view, sort_ns, ann_mtime_ns, st.st_mtime_ns, st.st_size, cid, tpath, ann_title))

    # Fast path: scan annotations/*.pbtxt (~1.6ms for 600+ files) instead of all 1500+ brain dirs.
    ann_root = annotations_dir()
    ann_entries: list[tuple[int, str, str]] = []
    if ann_root.is_dir():
        try:
            with os.scandir(ann_root) as it:
                for e in it:
                    if not e.name.endswith(".pbtxt"):
                        continue
                    try:
                        ann_entries.append((e.stat().st_mtime_ns, e.name[:-6], e.path))
                    except OSError:
                        continue
        except OSError:
            ann_entries = []
        if ann_entries:
            ann_entries.sort(key=lambda x: x[0], reverse=True)
            fast_cap = max(_FAST_ANN_CANDIDATES, limit * 4)
            for ann_mt, cid, apath in ann_entries[:fast_cap]:
                if "/" in cid or not is_valid_conv_id(cid):
                    continue
                _check_conv(cid, root / cid, Path(apath), ann_mt)
            # If window title didn't match top fast_cap (e.g. user jumped to an older chat),
            # match against remaining cached/disk annotations without re-statting transcripts.
            if title_cands and not has_title_match and len(ann_entries) > fast_cap:
                for ann_mt, cid, apath in ann_entries[fast_cap:]:
                    if cid in seen_ids or "/" in cid or not is_valid_conv_id(cid):
                        continue
                    _t, full_title, _v = _read_annotation_full(cid, Path(apath))
                    t_rank, _ = _match_title_score(full_title, title_cands)
                    if t_rank > 0:
                        _check_conv(cid, root / cid, Path(apath), ann_mt)
                        if t_rank == 2:
                            break

    # Also check recent presence locks so brand-new chats without annotations appear immediately.
    pres_root = app_data_dir() / "presence"
    if pres_root.is_dir():
        try:
            locks: list[tuple[int, str]] = []
            with os.scandir(pres_root) as it:
                for e in it:
                    if e.name.endswith(".lock"):
                        try:
                            locks.append((e.stat().st_mtime_ns, e.name[:-5]))
                        except OSError:
                            continue
            locks.sort(reverse=True)
            for _, cid in locks[:12]:
                if cid not in seen_ids and "/" not in cid and is_valid_conv_id(cid):
                    _check_conv(cid, root / cid)
        except OSError:
            pass

    # Fallback: full brain scan only when fast path yielded fewer than requested (or v1 layout exists).
    if len(found) < limit or (root / "v1").is_dir():
        try:
            with os.scandir(root) as it:
                for entry in it:
                    if not entry.is_dir():
                        continue
                    if entry.name == "v1":
                        try:
                            for prov in Path(entry.path).iterdir():
                                if not prov.is_dir():
                                    continue
                                for acct in prov.iterdir():
                                    if not acct.is_dir():
                                        continue
                                    for conv in acct.iterdir():
                                        if conv.is_dir():
                                            _check_conv(f"v1/{prov.name}/{acct.name}/{conv.name}", conv)
                        except OSError:
                            continue
                    elif entry.name not in seen_ids:
                        _check_conv(entry.name, Path(entry.path))
        except OSError:
            if not found:
                return []

    found.sort(key=lambda x: (x[0], x[1], x[2], x[3], x[4], x[5]), reverse=True)
    return [
        ConvEntry(cid, tpath, sort_ns, size, ann_title or _quick_title(tpath, mtime_ns) or cid.rsplit("/", 1)[-1][:8])
        for _tr, _tl, _hv, sort_ns, _amt, mtime_ns, size, cid, tpath, ann_title in found[:limit]
    ]


def resolve_transcript(conv_id: str) -> Path | None:
    if not is_valid_conv_id(conv_id):
        return None
    root = brain_dir()
    cdir = safe_conv_dir(root, conv_id)
    if cdir is None:
        return None
    p = cdir / ".system_generated" / "logs" / "transcript.jsonl"
    try:
        if not p.resolve().is_relative_to(root.resolve()):
            return None
    except (OSError, ValueError):
        return None
    return p if p.is_file() else None


def analyze_transcript(conv_id: str) -> dict[str, Any]:
    if not is_valid_conv_id(conv_id):
        return {"conversationId": conv_id, "found": False, "turns": [], "codex": empty_codex_summary()}
    codex = analyze_codex_for_conversation(brain_dir(), conv_id)
    ann_title, _ = _read_annotation(conv_id)
    short_id = conv_id.rsplit("/", 1)[-1][:8]
    path = resolve_transcript(conv_id)
    if not path:
        return {
            "conversationId": conv_id,
            "title": ann_title or short_id,
            "found": False,
            "updatedAt": datetime.now().strftime("%H:%M:%S"),
            "turns": [],
            "codex": codex,
        }
    try:
        st = path.stat()
    except OSError:
        return {
            "conversationId": conv_id,
            "title": ann_title or short_id,
            "found": False,
            "updatedAt": datetime.now().strftime("%H:%M:%S"),
            "turns": [],
            "codex": codex,
        }

    key = str(path)
    hit = _parse_cache.get(key)
    if hit and hit[0] == st.st_mtime_ns and hit[1] == st.st_size:
        if ann_title:
            hit[2]["title"] = ann_title
        out = dict(hit[2])
        out["codex"] = codex
        return out

    turns: list[dict[str, Any]] = []
    step_counts = {"user": 0, "planner": 0, "tool": 0, "error": 0, "total": 0}
    total_in = total_cache = total_out = 0
    in_usd_sum = cache_usd_sum = out_usd_sum = saved_usd_sum = 0.0
    model_map: dict[str, dict[str, Any]] = {}
    prev_ctx: int | None = None
    compactions = 0
    saw_pr_since_checkpoint = True
    pending_compaction: dict[str, Any] | None = None
    title = ann_title

    try:
        text = path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return {
            "conversationId": conv_id,
            "title": ann_title or short_id,
            "found": False,
            "updatedAt": datetime.now().strftime("%H:%M:%S"),
            "turns": [],
            "codex": codex,
        }

    for line in text.splitlines():
        if not line.strip():
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        step_counts["total"] += 1
        typ = obj.get("type")
        if typ == "USER_INPUT":
            step_counts["user"] += 1
            if not title:
                s = _clean_snippet(obj.get("content", ""), 22)
                if s and not s.startswith("/"):
                    title = s
        elif typ == "ERROR_MESSAGE":
            step_counts["error"] += 1
        elif typ == "CHECKPOINT":
            cp_in = int(obj.get("input_tokens") or 0)
            cp_cache = int(obj.get("cache_read_tokens") or 0)
            cp_out = int(obj.get("output_tokens") or 0)
            cp_ctx = cp_in + cp_cache
            cp_step = obj.get("step_index", len(turns))
            cp_at = obj.get("created_at") or ""
            if saw_pr_since_checkpoint:
                pre_ctx = prev_ctx if prev_ctx is not None else cp_ctx
                compactions += 1
                pending_compaction = {
                    "step": cp_step,
                    "createdAt": cp_at,
                    "preContextTokens": pre_ctx,
                    "summaryOutputTokens": cp_out,
                    "measuredPostTokens": None,
                }
                saw_pr_since_checkpoint = False
            elif pending_compaction is not None:
                pending_compaction["step"] = cp_step
                pending_compaction["createdAt"] = cp_at
                pending_compaction["summaryOutputTokens"] = cp_out
                if cp_ctx > 0:
                    pending_compaction["measuredPostTokens"] = cp_ctx
                    prev_ctx = cp_ctx
        elif typ == "PLANNER_RESPONSE":
            step_counts["planner"] += 1
            in_tok = int(obj.get("input_tokens") or 0)
            cache_tok = int(obj.get("cache_read_tokens") or 0)
            out_tok = int(obj.get("output_tokens") or 0)
            ctx_tok = in_tok + cache_tok
            total_in += in_tok
            total_cache += cache_tok
            total_out += out_tok

            model = str(obj.get("model") or "")
            rate = resolve_pricing(model, ctx_tok)
            in_usd = (in_tok / 1_000_000) * rate["input"]
            cache_usd = (cache_tok / 1_000_000) * rate["cache"]
            out_usd = (out_tok / 1_000_000) * rate["output"]
            turn_usd = in_usd + cache_usd + out_usd
            saved_usd = (cache_tok / 1_000_000) * max(0.0, rate["input"] - rate["cache"])
            in_usd_sum += in_usd
            cache_usd_sum += cache_usd
            out_usd_sum += out_usd
            saved_usd_sum += saved_usd

            mkey = model or "(unknown)"
            magg = model_map.setdefault(
                mkey,
                {"model": mkey, "pricingLabel": rate["label"], "calls": 0, "costUsd": 0.0, "cacheSavedUsd": 0.0},
            )
            magg["calls"] += 1
            magg["costUsd"] += turn_usd
            magg["cacheSavedUsd"] += saved_usd

            if not saw_pr_since_checkpoint and pending_compaction is not None:
                delta = ctx_tok - pending_compaction["preContextTokens"]
                compacted = True
            else:
                delta = ctx_tok if prev_ctx is None else ctx_tok - prev_ctx
                compacted = prev_ctx is not None and prev_ctx > 10_000 and ctx_tok < prev_ctx * 0.75
                if compacted:
                    compactions += 1
            prev_ctx = ctx_tok
            saw_pr_since_checkpoint = True
            pending_compaction = None

            turns.append(
                {
                    "step": obj.get("step_index", len(turns)),
                    "createdAt": obj.get("created_at") or "",
                    "model": model,
                    "inputTokens": in_tok,
                    "cacheReadTokens": cache_tok,
                    "outputTokens": out_tok,
                    "contextTokens": ctx_tok,
                    "delta": delta,
                    "compacted": compacted,
                    "cacheHitPct": (cache_tok / ctx_tok * 100.0) if ctx_tok > 0 else 0.0,
                    "costUsd": turn_usd,
                }
            )
        else:
            step_counts["tool"] += 1

    latest = turns[-1] if turns else None
    total_prompt = total_in + total_cache
    data = {
        "conversationId": conv_id,
        "title": title or conv_id[:8],
        "found": True,
        "updatedAt": datetime.fromtimestamp(st.st_mtime).strftime("%H:%M:%S"),
        "model": latest["model"] if latest else "",
        "defaultLimit": default_context_limit(latest["model"] if latest else ""),
        "pricing": resolve_pricing(latest["model"], latest["contextTokens"]) if latest else None,
        "current": latest,
        "pendingCompaction": pending_compaction,
        "totals": {
            "calls": len(turns),
            "inputTokens": total_in,
            "cacheReadTokens": total_cache,
            "outputTokens": total_out,
            "overallCacheHitPct": (total_cache / total_prompt * 100.0) if total_prompt > 0 else 0.0,
            "compactionCount": compactions,
            "cost": {
                "totalUsd": in_usd_sum + cache_usd_sum + out_usd_sum,
                "inputUsd": in_usd_sum,
                "cacheUsd": cache_usd_sum,
                "outputUsd": out_usd_sum,
                "cacheSavedUsd": saved_usd_sum,
            },
            "byModel": sorted(model_map.values(), key=lambda x: x["costUsd"], reverse=True),
        },
        "stepCounts": step_counts,
        "turns": turns,
    }
    if len(_parse_cache) > 24:
        _parse_cache.pop(next(iter(_parse_cache)))
    _parse_cache[key] = (st.st_mtime_ns, st.st_size, data)
    out = dict(data)
    out["codex"] = codex
    return out


def summarize_recent_conversations(convs: list[ConvEntry], limit: int = 8) -> list[dict[str, Any]]:
    summaries: list[dict[str, Any]] = []
    for c in convs[:limit]:
        data = analyze_transcript(c.conv_id)
        cur = data.get("current") if data.get("found") else None
        pending = data.get("pendingCompaction")
        cost = (data.get("totals") or {}).get("cost") or {}
        cdx = data.get("codex") or {}
        has_cur = bool(cur) or bool(pending and pending.get("measuredPostTokens") is not None)
        eff_ctx = (
            int(pending["measuredPostTokens"])
            if (pending and pending.get("measuredPostTokens") is not None)
            else (int(cur["contextTokens"]) if cur else 0)
        )
        summaries.append(
            {
                "convId": c.conv_id,
                "title": data.get("title") or c.title,
                "model": data.get("model") or "",
                "defaultLimit": int(data.get("defaultLimit") or 1_000_000),
                "hasCurrent": has_cur,
                "contextTokens": eff_ctx,
                "pendingCompaction": bool(pending),
                "measuredPostCompaction": bool(pending and pending.get("measuredPostTokens") is not None),
                "costUsd": float(cost.get("totalUsd") or 0.0),
                "codexRoots": int(cdx.get("sessionCount") or 0),
                "codexSubs": int(cdx.get("subagentCount") or 0),
                "codexRunning": int(cdx.get("runningCount") or 0),
                "updatedAt": data.get("updatedAt") or "",
            }
        )
    return summaries


def fmt_tok(n: int | float) -> str:
    abs_n = abs(n)
    if abs_n >= 1_000_000:
        return f"{n / 1_000_000:.2f}M"
    if abs_n >= 10_000:
        return f"{n / 1_000:.1f}K"
    if abs_n >= 1_000:
        return f"{n / 1_000:.2f}K"
    return str(int(round(n)))


def fmt_cost(usd: float, currency: str = "USD") -> str:
    val = usd * USD_TO_CNY if currency == "CNY" else usd
    sym = "¥" if currency == "CNY" else "$"
    if val == 0:
        return f"{sym}0.00"
    if val < 0.001:
        return f"{sym}{val:.4f}"
    if val < 0.1:
        return f"{sym}{val:.3f}"
    return f"{sym}{val:.2f}"


def short_model(model: str) -> str:
    s = re.sub(r"^gemini-", "", model or "", flags=re.I)
    s = re.sub(r"-preview$", "", s, flags=re.I)
    s = re.sub(r"-medium$", "-m", s, flags=re.I)
    s = re.sub(r"-high$", "-h", s, flags=re.I)
    s = re.sub(r"-low$", "-l", s, flags=re.I)
    return s or "-"


def short_codex_model(model: str, effort: str = "") -> str:
    s = re.sub(r"^gpt-", "", model or "", flags=re.I)
    s = re.sub(r"-preview$", "", s, flags=re.I)
    s = s or "-"
    ef = (effort or "").strip().lower()
    if ef:
        tag = {"high": "h", "medium": "m", "low": "l", "xhigh": "xh", "minimal": "min"}.get(ef, ef[0])
        return f"{s}({tag})"
    return s


if __name__ == "__main__":
    convs = list_recent_conversations(5)
    print(f"Found {len(convs)} recent conversations:")
    for c in convs:
        info = analyze_transcript(c.conv_id)
        cur = info.get("current") or {}
        cost = info.get("totals", {}).get("cost", {}).get("totalUsd", 0.0)
        print(f"  {c.conv_id[:8]} | {c.title} | ctx={fmt_tok(cur.get('contextTokens', 0))} | cost={fmt_cost(cost)}")
