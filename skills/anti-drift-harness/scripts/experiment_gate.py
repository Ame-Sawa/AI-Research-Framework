#!/usr/bin/env python3
"""L2 project-level experiment ledger and Anti-Fine-Tuning Gate.

Appends experiment results to `experiments/ledger.jsonl`, checks whether a route
has entered a plateau or violated hard guardrail metrics, and writes
`.agents/.gate_lock.json` so the L1 `drift_guard.py` hook physically blocks
further heuristic edits on the stalled script.
"""

from __future__ import annotations

import argparse
import json
import operator
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

OPS = {
    ">=": operator.ge,
    ">": operator.gt,
    "<=": operator.le,
    "<": operator.lt,
    "==": operator.eq,
}


@dataclass
class GateResult:
    triggered: bool
    reasons: list[str] = field(default_factory=list)
    lock_file: Path | None = None
    ledger_file: Path | None = None
    recent_runs: list[dict[str, Any]] = field(default_factory=list)


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _load_ledger(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    rows: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
            if isinstance(obj, dict):
                rows.append(obj)
        except json.JSONDecodeError:
            continue
    return rows


def _write_lock(lock_file: Path, script_path: str, route: str, reason: str, locked_at: str) -> None:
    lock_file.parent.mkdir(parents=True, exist_ok=True)
    data: dict[str, Any] = {"schema_version": "1.0", "locks": {}}
    if lock_file.is_file():
        try:
            loaded = json.loads(lock_file.read_text(encoding="utf-8-sig"))
            if isinstance(loaded, dict):
                data = loaded
        except json.JSONDecodeError:
            pass
    locks = data.setdefault("locks", {})
    if not isinstance(locks, dict):
        locks = {}
        data["locks"] = locks

    norm_key = script_path.replace("\\", "/")
    locks[norm_key] = {
        "route": route,
        "reason": reason,
        "locked_at": locked_at,
        "unlock_requires": "subagent_review",
    }
    lock_file.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _format_trend_table(runs: list[dict[str, Any]], route: str, reasons: list[str]) -> str:
    lines = [
        f"[Experiment Gate] TRIGGERED for route `{route}`:",
        *[f"  - {r}" for r in reasons],
        "",
        "Recent runs (up to last 4):",
        "  # | timestamp            | primary | guardrails",
        "  --+----------------------+---------+-----------",
    ]
    tail = runs[-4:]
    start_idx = max(1, len(runs) - len(tail) + 1)
    for idx, row in enumerate(tail, start=start_idx):
        ts = str(row.get("ts", ""))[:20].ljust(20)
        prim = f"{float(row.get('primary', 0.0)):7.2f}"
        gr = json.dumps(row.get("guardrails", {}), ensure_ascii=False)
        lines.append(f"  {idx} | {ts} | {prim} | {gr}")
    lines.append(
        "\nAction: 启发式脚本已被写入 `.agents/.gate_lock.json` 锁定。"
        "请先做第一性原理复盘或派发只读 subagent 审查，再决定切换结构性方案。"
    )
    return "\n".join(lines)


def record_and_check_gate(
    workspace_root: str | Path,
    route: str,
    script_path: str,
    primary_metric: float,
    guardrails: dict[str, float] | None = None,
    guardrail_rules: dict[str, tuple[str, float]] | None = None,
    *,
    patience: int = 2,
    min_gain: float = 2.0,
    ledger_relpath: str = "experiments/ledger.jsonl",
    lock_relpath: str = ".agents/.gate_lock.json",
    emit_stderr: bool = True,
) -> GateResult:
    ws = Path(workspace_root).resolve()
    ledger_file = ws / ledger_relpath
    lock_file = ws / lock_relpath
    ledger_file.parent.mkdir(parents=True, exist_ok=True)

    now = _utc_now()
    entry = {
        "ts": now,
        "route": route,
        "script": script_path.replace("\\", "/"),
        "primary": float(primary_metric),
        "guardrails": dict(guardrails or {}),
    }
    with ledger_file.open("a", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(entry, ensure_ascii=False) + "\n")

    all_rows = _load_ledger(ledger_file)
    route_rows = [r for r in all_rows if r.get("route") == route]
    reasons: list[str] = []

    # 1. Plateau check: last `patience` runs all fail to beat prior best by `min_gain`
    if patience >= 1 and len(route_rows) >= patience + 1:
        prior_best = max(float(r["primary"]) for r in route_rows[:-patience])
        tail = route_rows[-patience:]
        gains = [float(r["primary"]) - prior_best for r in tail]
        if all(g < min_gain for g in gains):
            vals = " -> ".join(f"{float(r['primary']):.2f}" for r in tail)
            reasons.append(
                f"连续 {patience} 轮相对历史最佳 ({prior_best:.2f}) 增量均 < {min_gain:.2f} ({vals})"
            )

    # 2. Guardrail rules check on current run
    for metric, rule in (guardrail_rules or {}).items():
        if metric not in entry["guardrails"]:
            continue
        op_str, bound = rule
        op_fn = OPS.get(op_str)
        if op_fn is None:
            continue
        actual = float(entry["guardrails"][metric])
        if not op_fn(actual, float(bound)):
            reasons.append(f"护栏指标 `{metric}` 违约：{actual} 不满足 {op_str} {bound}")

    if reasons:
        joined = "；".join(reasons)
        _write_lock(lock_file, script_path, route, joined, now)
        if emit_stderr:
            sys.stderr.write(_format_trend_table(route_rows, route, reasons) + "\n")
        return GateResult(
            triggered=True,
            reasons=reasons,
            lock_file=lock_file,
            ledger_file=ledger_file,
            recent_runs=route_rows[-4:],
        )

    return GateResult(
        triggered=False,
        reasons=[],
        lock_file=None,
        ledger_file=ledger_file,
        recent_runs=route_rows[-4:],
    )


def _parse_kv_floats(items: list[str]) -> dict[str, float]:
    out: dict[str, float] = {}
    for item in items:
        k, v = item.split("=", 1)
        out[k.strip()] = float(v.strip())
    return out


def _parse_rules(items: list[str]) -> dict[str, tuple[str, float]]:
    out: dict[str, tuple[str, float]] = {}
    for item in items:
        for op_str in (">=", "<=", "==", ">", "<"):
            if op_str in item:
                k, v = item.split(op_str, 1)
                out[k.strip()] = (op_str, float(v.strip()))
                break
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Record experiment metrics and enforce Anti-Fine-Tuning Gate.")
    parser.add_argument("--workspace", default=".", help="Project workspace root")
    parser.add_argument("--route", required=True, help="Route / strategy identifier")
    parser.add_argument("--script", required=True, help="Script path to lock if gate triggers")
    parser.add_argument("--primary", type=float, required=True, help="Primary evaluation metric")
    parser.add_argument("--guardrail", action="append", default=[], help="Metric as key=value (repeatable)")
    parser.add_argument("--rule", action="append", default=[], help="Guardrail rule e.g. survival>=75 (repeatable)")
    parser.add_argument("--patience", type=int, default=2, help="Consecutive stalled runs before locking")
    parser.add_argument("--min-gain", type=float, default=2.0, help="Minimum gain over prior best")
    args = parser.parse_args(argv)

    res = record_and_check_gate(
        workspace_root=args.workspace,
        route=args.route,
        script_path=args.script,
        primary_metric=args.primary,
        guardrails=_parse_kv_floats(args.guardrail),
        guardrail_rules=_parse_rules(args.rule),
        patience=args.patience,
        min_gain=args.min_gain,
    )
    return 2 if res.triggered else 0


if __name__ == "__main__":
    raise SystemExit(main())
