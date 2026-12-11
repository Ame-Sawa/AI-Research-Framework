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
import random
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
    tier: str = "gate"
    gate_passed: bool = False
    gate_block_reasons: list[str] = field(default_factory=list)
    ci95: tuple[float, float] | None = None


def bootstrap_ci95(scores: list[float], n_boot: int = 2000, seed: int = 2026) -> tuple[float, float] | None:
    """Deterministic percentile Bootstrap 95% CI on episode-level scores."""
    n = len(scores)
    if n == 0:
        return None
    if n == 1:
        v = float(scores[0])
        return (round(v, 4), round(v, 4))
    rng = random.Random(seed)
    vals = [float(x) for x in scores]
    means: list[float] = []
    for _ in range(n_boot):
        s = 0.0
        for _ in range(n):
            s += vals[rng.randrange(n)]
        means.append(s / n)
    means.sort()
    lo = means[int(0.025 * (n_boot - 1))]
    hi = means[int(0.975 * (n_boot - 1))]
    return (round(lo, 4), round(hi, 4))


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


def _write_lock(lock_file: Path, watched_files: list[str], route: str, route_family: str, reason: str, locked_at: str) -> None:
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

    for path in watched_files:
        locks[path] = {
            "route": route,
            "route_family": route_family,
            "reason": reason,
            "locked_at": locked_at,
            "unlock_requires": "subagent_review",
        }
    lock_file.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _project_contract(ws: Path) -> dict[str, Any]:
    try:
        config = json.loads((ws / ".agents" / "DRIFT_GUARD.json").read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return {}
    return config.get("project_gate_contract", {})


def _route_family(route: str, prefixes: dict[str, str]) -> str:
    prefix = max((prefix for prefix in prefixes if route.startswith(prefix)), key=len, default=None)
    return prefixes[prefix] if prefix is not None else route


def _plateau_reasons(values, metric, higher_is_better, patience, min_gain, macro_window, macro_min_gain):
    reasons = []
    best = max if higher_is_better else min
    direction = 1 if higher_is_better else -1
    if patience >= 1 and len(values) > patience:
        prior_best = best(values[:-patience])
        tail = values[-patience:]
        if all(direction * (value - prior_best) < min_gain for value in tail):
            vals = " -> ".join(f"{value:.2f}" for value in tail)
            reasons.append(f"`{metric}` 连续 {patience} 轮相对历史最佳 ({prior_best:.2f}) 增量均 < {min_gain:.2f} ({vals})")
    if macro_window is not None and macro_window >= 2 and macro_min_gain is not None and len(values) > macro_window:
        gain = direction * (best(values[-macro_window:]) - best(values[:-macro_window]))
        if gain < macro_min_gain:
            reasons.append(f"`{metric}` macro-window ({macro_window} runs): gain {gain:.4g} < {macro_min_gain:.4g}")
    return reasons


def _guardrail_violations(metrics, rules, delivery, physical, tier):
    reasons, advisories = [], []
    for metric, rule in rules.items():
        if metric not in metrics:
            continue
        if isinstance(rule, (float, int)) and metric in delivery:
            op_str, bound = "<=", rule
        elif isinstance(rule, dict):
            op_str, bound = rule.get("op"), rule.get("bound")
        else:
            op_str, bound = rule
        op_fn = OPS.get(op_str)
        actual = float(metrics[metric])
        if op_fn is None or op_fn(actual, float(bound)):
            continue
        latency = "latency" in metric.casefold() or metric.casefold().endswith("round_ms")
        if tier == "ceiling" and (metric in delivery or (latency and metric not in physical)):
            advisories.append(f"[ceiling-advisory] `{metric}`={actual} 超出交付预算 {op_str} {bound}（扩容测绘期放行，不锁脚本）")
        else:
            reasons.append(f"护栏指标 `{metric}` 违约：{actual} 不满足 {op_str} {bound}")
    return reasons, advisories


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
        "请先做第一性原理复盘并派发只读 subagent 做零上下文对抗审查（含「非物理妥协反拷问」："
        "区分业务/物理硬约束 vs 迁就慢实现或迎合单边护栏的临时截断），再决定切换结构性方案。"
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
    tier: str = "gate",
    n_episodes: int | None = None,
    min_gate_episodes: int = 72,
    change_note: str = "",
    episode_scores: list[float] | None = None,
    ledger_relpath: str = "experiments/ledger.jsonl",
    lock_relpath: str = ".agents/.gate_lock.json",
    emit_stderr: bool = True,
    route_family: str | None = None,
    watched_files: list[str] | None = None,
    higher_is_better: bool | None = None,
    macro_window: int | None = None,
    macro_min_gain: float | None = None,
) -> GateResult:
    ws = Path(workspace_root).resolve()
    ledger_file = ws / ledger_relpath
    lock_file = ws / lock_relpath
    ledger_file.parent.mkdir(parents=True, exist_ok=True)

    norm_tier = tier.strip().lower()
    if norm_tier not in ("smoke", "ceiling", "gate"):
        raise ValueError(f"Unsupported tier `{tier}`; expected 'smoke', 'ceiling', or 'gate'.")

    contract = _project_contract(ws)
    prefixes = contract.get("route_family_prefixes", {})
    eff_family = route_family if route_family is not None else _route_family(route, prefixes)
    files = [*(watched_files or []), *contract.get("route_family_files", {}).get(eff_family, []), script_path]
    lock_paths = list(dict.fromkeys(path.replace("\\", "/") for path in files))

    ci95 = bootstrap_ci95(episode_scores) if episode_scores else None
    eff_n = len(episode_scores) if episode_scores else n_episodes

    now = _utc_now()
    entry: dict[str, Any] = {
        "ts": now,
        "tier": norm_tier,
        "route": route,
        "route_family": eff_family,
        "script": script_path.replace("\\", "/"),
        "primary": float(primary_metric),
        "guardrails": dict(guardrails or {}),
    }
    if eff_n is not None:
        entry["n_episodes"] = int(eff_n)
    if ci95 is not None:
        entry["ci95"] = [ci95[0], ci95[1]]
    if change_note:
        entry["change_note"] = change_note

    family_rows = [
        row for row in _load_ledger(ledger_file)
        if (row.get("route_family") or _route_family(str(row.get("route", "")), prefixes)) == eff_family
        and (norm_tier == "smoke" or str(row.get("tier", "gate")).lower() == norm_tier)
    ]
    family_rows.append(entry)
    gate_block_reasons: list[str] = []
    reasons: list[str] = []
    if norm_tier == "smoke":
        gate_block_reasons.append("tier=smoke (diagnostics/fast-check only; not an official Gate pass)")
    elif norm_tier == "ceiling":
        gate_block_reasons.append(
            "tier=ceiling (Oracle Ceiling & Scaling Check; delivery latency budgets relaxed, not an official Gate pass)"
        )
    elif eff_n is None or int(eff_n) < int(min_gate_episodes):
        gate_block_reasons.append(
            f"样本量不足：n_episodes={eff_n} < min_gate_episodes={min_gate_episodes}（禁止小样本宣告过关）"
        )

    if norm_tier != "smoke":
        plateau = contract.get("ceiling_plateau", {}) if norm_tier == "ceiling" else {}
        if plateau.get("enabled", True):
            metric = plateau.get("metric")
            hib = higher_is_better if higher_is_better is not None else True
            if metric and metric in entry["guardrails"]:
                metrics = [row.get("guardrails", {}) for row in family_rows]
                values = [float(metrics_row[metric]) for metrics_row in metrics if metric in metrics_row]
                hib = plateau.get("higher_is_better", hib)
                patience = plateau.get("patience", patience)
                min_gain = plateau.get("min_gain", min_gain)
            else:
                metric = "primary"
                values = [float(row["primary"]) for row in family_rows]
            reasons.extend(_plateau_reasons(
                values, metric, hib, patience, min_gain,
                plateau.get("macro_window", macro_window), plateau.get("macro_min_gain", macro_min_gain),
            ))

        delivery = contract.get("delivery_budgets", {})
        physical = contract.get("physical_invariants", {})
        violations, advisory_notes = _guardrail_violations(
            entry["guardrails"], delivery | (guardrail_rules or {}) | physical, delivery, physical, norm_tier,
        )
        reasons.extend(violations)
        if advisory_notes:
            entry["ceiling_advisory"] = advisory_notes
            gate_block_reasons.extend(advisory_notes)
            if emit_stderr:
                sys.stderr.write("\n".join(advisory_notes) + "\n")

    gate_passed = (not reasons) and (not gate_block_reasons)
    entry["gate_passed"] = gate_passed
    if norm_tier == "gate" and gate_block_reasons:
        entry["gate_block_reasons"] = gate_block_reasons

    with ledger_file.open("a", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(entry, ensure_ascii=False) + "\n")

    if reasons:
        _write_lock(lock_file, lock_paths, route, eff_family, "；".join(reasons), now)
        if emit_stderr:
            sys.stderr.write(_format_trend_table(family_rows, route, reasons) + "\n")
    elif norm_tier == "gate" and gate_block_reasons and emit_stderr:
        sys.stderr.write(
            f"[Experiment Gate] NOT CERTIFIED for route `{route}`: "
            + "；".join(gate_block_reasons) + "\n"
        )

    return GateResult(
        triggered=bool(reasons),
        reasons=reasons,
        lock_file=lock_file if reasons else None,
        ledger_file=ledger_file,
        recent_runs=family_rows[-4:],
        tier=norm_tier,
        gate_passed=gate_passed,
        gate_block_reasons=gate_block_reasons + reasons,
        ci95=ci95,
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
    parser.add_argument("--route-family", help="Route family override")
    parser.add_argument("--script", required=True, help="Script path to lock if gate triggers")
    parser.add_argument("--watched-file", action="append", help="Additional file to lock (repeatable)")
    parser.add_argument("--primary", type=float, required=True, help="Primary evaluation metric")
    parser.add_argument("--guardrail", action="append", default=[], help="Metric as key=value (repeatable)")
    parser.add_argument("--rule", action="append", default=[], help="Guardrail rule e.g. survival>=75 (repeatable)")
    parser.add_argument("--patience", type=int, default=2, help="Consecutive stalled runs before locking")
    parser.add_argument("--min-gain", type=float, default=2.0, help="Minimum gain over prior best")
    parser.add_argument("--lower-is-better", action="store_false", dest="higher_is_better", default=None)
    parser.add_argument("--macro-window", type=int, help="Number of recent runs for macro plateau detection")
    parser.add_argument("--macro-min-gain", type=float, help="Minimum gain in the macro window")
    parser.add_argument("--tier", choices=("smoke", "ceiling", "gate"), default="gate", help="Evaluation tier: smoke, ceiling (scaling probe), or gate (official)")
    parser.add_argument("--n-episodes", type=int, default=None, help="Total evaluated episodes across profiles")
    parser.add_argument("--min-gate-episodes", type=int, default=72, help="Minimum episodes required to certify Gate pass")
    parser.add_argument("--change-note", default="", help="Single-axis change description for attribution")
    parser.add_argument("--scores-json", default="", help="JSON list of episode-level scores for Bootstrap 95%% CI")
    args = parser.parse_args(argv)

    ep_scores = json.loads(args.scores_json) if args.scores_json else None
    res = record_and_check_gate(
        workspace_root=args.workspace,
        route=args.route,
        script_path=args.script,
        primary_metric=args.primary,
        guardrails=_parse_kv_floats(args.guardrail),
        guardrail_rules=_parse_rules(args.rule),
        patience=args.patience,
        min_gain=args.min_gain,
        tier=args.tier,
        n_episodes=args.n_episodes,
        min_gate_episodes=args.min_gate_episodes,
        change_note=args.change_note,
        episode_scores=ep_scores,
        route_family=args.route_family,
        watched_files=args.watched_file,
        higher_is_better=args.higher_is_better,
        macro_window=args.macro_window,
        macro_min_gain=args.macro_min_gain,
    )
    return 2 if res.triggered else 0


if __name__ == "__main__":
    raise SystemExit(main())
