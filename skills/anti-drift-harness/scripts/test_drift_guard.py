#!/usr/bin/env python3
"""Unit test suite for anti-drift-harness (L1 drift_guard + L2 experiment_gate + installer)."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS_DIR))

import drift_guard
import experiment_gate
import guardrails
import install_hooks
import relay_handoff


class TestAntiDriftHarness(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.ws = self.tmp / "repo"
        self.ws.mkdir()
        (self.ws / "AGENTS.md").write_text("# Agents Guide\n", encoding="utf-8")
        (self.ws / "docs" / "architecture").mkdir(parents=True)
        (self.ws / "docs" / "architecture" / "master_plan.md").write_text("# Master Plan\n", encoding="utf-8")
        self.state_root = self.tmp / "state"
        self.brain_root = self.tmp / "brain"
        self.cid = "conv-test-001"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _payload(self, event: str, tool_name: str | None = None, args: dict | None = None) -> dict:
        p = {
            "hookEventName": event,
            "conversationId": self.cid,
            "cwd": str(self.ws),
            "workspacePaths": [str(self.ws)],
        }
        if tool_name is not None:
            p["toolCall"] = {"name": tool_name, "args": args or {}}
        return p

    def _run(self, event: str, tool_name: str | None = None, args: dict | None = None, now: float = 1000.0) -> dict:
        return drift_guard.run_hook(
            self._payload(event, tool_name, args),
            state_root=self.state_root,
            brain_root=self.brain_root,
            now=now,
        )

    def test_patch_cycle_breaker_and_anchor_unlock(self) -> None:
        target = str(self.ws / "src" / "solver.py")
        for i in range(4):
            self.assertEqual(self._run("PreToolUse", "edit_file", {"Path": target})["decision"], "allow")
            self._run("PostToolUse", "edit_file", {"Path": target})
            self._run("PostToolUse", "run_command", {"CommandLine": "python solver.py"})

        # 5th edit must be denied
        res = self._run("PreToolUse", "edit_file", {"Path": target})
        self.assertEqual(res["decision"], "deny")
        self.assertIn("read_file", res["reason"])

        # Reading anchor doc unlocks immediately
        self._run("PostToolUse", "read_file", {"Path": str(self.ws / "docs" / "architecture" / "master_plan.md")})
        res_after = self._run("PreToolUse", "edit_file", {"Path": target})
        self.assertEqual(res_after["decision"], "allow")

    def test_ignore_prefix_not_counted_as_patch_cycle(self) -> None:
        doc_file = str(self.ws / "docs" / "notes.py")
        for _ in range(6):
            self._run("PostToolUse", "edit_file", {"Path": doc_file})
            self._run("PostToolUse", "run_command", {"CommandLine": "echo ok"})
        res = self._run("PreToolUse", "edit_file", {"Path": doc_file})
        self.assertEqual(res["decision"], "allow")

    def test_pre_invocation_steps_and_token_warnings_with_cooldown(self) -> None:
        # Step-based warning at 25 steps
        for _ in range(25):
            self._run("PostToolUse", "run_command", {"CommandLine": "echo step"})
        msg1 = self._run("PreInvocation", now=1000.0)
        self.assertIn("injectSteps", msg1)
        # Cooldown suppresses immediate repeat
        self.assertEqual(self._run("PreInvocation", now=1010.0), {})

        # Critical token warning from transcript.jsonl
        log_dir = self.brain_root / self.cid / ".system_generated" / "logs"
        log_dir.mkdir(parents=True)
        (log_dir / "transcript.jsonl").write_text(
            json.dumps({"input_tokens": 10000, "cache_read_tokens": 220000}) + "\n",
            encoding="utf-8",
        )
        crit = self._run("PreInvocation", now=1020.0)
        self.assertIn("injectSteps", crit)
        self.assertIn("/compact", crit["injectSteps"][0]["systemMessage"]["systemMessage"])
        # Immediate repeat suppressed by cooldown (<180s and <5 steps)
        self.assertEqual(self._run("PreInvocation", now=1050.0), {})
        # After 180s fires again
        crit2 = self._run("PreInvocation", now=1250.0)
        self.assertIn("injectSteps", crit2)

    def test_l2_experiment_gate_plateau_and_l1_subagent_unlock(self) -> None:
        script = "scratch/stage_m3.py"
        r1 = experiment_gate.record_and_check_gate(self.ws, "m3", script, 14.9, {"survival": 90.0}, {"survival": (">=", 75.0)}, emit_stderr=False)
        self.assertFalse(r1.triggered)
        r2 = experiment_gate.record_and_check_gate(self.ws, "m3", script, 13.7, {"survival": 88.0}, {"survival": (">=", 75.0)}, emit_stderr=False)
        self.assertFalse(r2.triggered)
        r3 = experiment_gate.record_and_check_gate(self.ws, "m3", script, 15.2, {"survival": 90.0}, {"survival": (">=", 75.0)}, emit_stderr=False)
        self.assertTrue(r3.triggered)
        self.assertIsNotNone(r3.lock_file)
        self.assertTrue(r3.lock_file.is_file())

        # L1 blocks editing the locked script (even via absolute path outside repo matching suffix)
        ext_path = str(self.tmp / "brain" / "scratch" / "stage_m3.py")
        deny = self._run("PreToolUse", "edit_file", {"Path": ext_path})
        self.assertEqual(deny["decision"], "deny")
        self.assertIn("invoke_subagent", deny["reason"])

        # Reading anchor alone does NOT unlock L2 hard lock
        self._run("PostToolUse", "read_file", {"Path": str(self.ws / "AGENTS.md")})
        self.assertEqual(self._run("PreToolUse", "edit_file", {"Path": ext_path})["decision"], "deny")

        # Invoking subagent unlocks L2 lock for this session
        self._run("PostToolUse", "invoke_subagent", {"TypeName": "research", "Prompt": "review"})
        self.assertEqual(self._run("PreToolUse", "edit_file", {"Path": ext_path})["decision"], "allow")

    def test_l2_guardrail_violation(self) -> None:
        r = experiment_gate.record_and_check_gate(
            self.ws, "m4", "src/gov.py", 45.0,
            {"survival": 60.0}, {"survival": (">=", 75.0)},
            emit_stderr=False,
        )
        self.assertTrue(r.triggered)
        self.assertTrue(any("survival" in x for x in r.reasons))

    def _write_config(self, config: dict) -> None:
        agents = self.ws / ".agents"
        agents.mkdir(exist_ok=True)
        (agents / "DRIFT_GUARD.json").write_text(json.dumps(config), encoding="utf-8")

    def _ceiling_runs(self, placements: tuple[float, ...]) -> list[experiment_gate.GateResult]:
        self._write_config({"project_gate_contract": {
            "route_family_prefixes": {"v4_": "other_family", "v4_o2_": "v4_o2_ablation"},
            "route_family_files": {"v4_o2_ablation": [
                "scratch/exp_v4_o2_ablation.py", "scratch/v4_o2_ablation_core.py",
            ]},
            "delivery_budgets": {"max_round_ms": ["<=", 5000]},
            "physical_invariants": {"valid_fraction": [">=", 0.9]},
            "ceiling_plateau": {
                "enabled": True, "metric": "expected_placement", "higher_is_better": False,
                "patience": 2, "min_gain": 0.25,
            },
        }})
        return [
            experiment_gate.record_and_check_gate(
                self.ws, f"v4_o2_{arm}", "scratch/exp_v4_o2_ablation.py", primary_metric=index * 10,
                guardrails={"expected_placement": placement, "max_round_ms": 100000},
                tier="ceiling", emit_stderr=False,
            )
            for index, (arm, placement) in enumerate(zip(("a1n", "a1r", "a1s"), placements))
        ]

    def test_l2_ceiling_plateau_locks_despite_route_laundering(self) -> None:
        results = self._ceiling_runs((7.01, 7.14, 7.05))
        self.assertEqual([result.triggered for result in results], [False, False, True])
        self.assertIn("expected_placement", results[-1].reasons[0])
        locks = json.loads(results[-1].lock_file.read_text(encoding="utf-8"))["locks"]
        self.assertEqual(list(locks), ["scratch/exp_v4_o2_ablation.py", "scratch/v4_o2_ablation_core.py"])
        for lock in locks.values():
            self.assertEqual(lock["route_family"], "v4_o2_ablation")
            self.assertEqual(lock["route"], "v4_o2_a1s")
        path = self.brain_root / "new-uuid" / "scratch" / "v4_o2_ablation_core.py"
        self.assertEqual(self._run("PreToolUse", "edit_file", {"Path": str(path)})["decision"], "deny")

    def test_l2_ceiling_progress_with_high_latency_does_not_lock(self) -> None:
        results = self._ceiling_runs((7.01, 6.30, 5.80))
        for result in results:
            self.assertFalse(result.triggered)
            self.assertFalse(result.gate_passed)
            self.assertIn("max_round_ms", result.recent_runs[-1]["ceiling_advisory"][0])
        self.assertFalse((self.ws / ".agents" / ".gate_lock.json").exists())

        for tier, should_lock in (("smoke", False), ("ceiling", True)):
            with self.subTest(tier=tier):
                result = experiment_gate.record_and_check_gate(
                    self.ws, "physical_probe", "scratch/probe.py", 10.0, {"valid_fraction": 0.8},
                    tier=tier, emit_stderr=False,
                )
                self.assertEqual(result.triggered, should_lock)
                self.assertFalse(result.gate_passed)
                self.assertEqual(result.recent_runs[-1]["route_family"], "physical_probe")

        for tier in ("gate", "ceiling"):
            with self.subTest(macro_tier=tier):
                results = [
                    experiment_gate.record_and_check_gate(
                        self.ws, f"macro_{index}", "scratch/macro.py", value, tier=tier,
                        route_family="macro", higher_is_better=False, patience=0,
                        macro_window=2, macro_min_gain=0.4, emit_stderr=False,
                    )
                    for index, value in enumerate((7.0, 6.8, 6.7))
                ]
                self.assertEqual([result.triggered for result in results], [False, False, True])
                self.assertIn("macro-window", results[-1].reasons[0])

    def test_installer_install_status_uninstall_preserves_existing(self) -> None:
        cfg_dir = self.tmp / "gemini_cfg"
        cfg_dir.mkdir()
        hooks_json = cfg_dir / "hooks.json"
        hooks_json.write_text(json.dumps({"existing-group": {"SessionStart": []}}), encoding="utf-8")

        self.assertEqual(install_hooks.main(["install", "--config-dir", str(cfg_dir)]), 0)
        self.assertTrue((cfg_dir / "hooks.json.bak").is_file())
        self.assertTrue((cfg_dir / "hooks" / "drift_guard.py").is_file())
        data = json.loads(hooks_json.read_text(encoding="utf-8"))
        self.assertIn("existing-group", data)
        self.assertIn("anti-drift-harness", data)

        # Idempotent status == 0
        self.assertEqual(install_hooks.main(["status", "--config-dir", str(cfg_dir)]), 0)

        # Uninstall leaves existing-group untouched
        self.assertEqual(install_hooks.main(["uninstall", "--config-dir", str(cfg_dir)]), 0)
        data_after = json.loads(hooks_json.read_text(encoding="utf-8"))
        self.assertIn("existing-group", data_after)
        self.assertNotIn("anti-drift-harness", data_after)
        self.assertFalse((cfg_dir / "hooks" / "drift_guard.py").exists())
        self.assertEqual(install_hooks.main(["status", "--config-dir", str(cfg_dir)]), 1)

    def test_cli_fail_open_on_malformed_json(self) -> None:
        proc = subprocess.run(
            [sys.executable, "-X", "utf8", str(SCRIPTS_DIR / "drift_guard.py"), "PreToolUse"],
            input="{malformed-json",
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(json.loads(proc.stdout), {"decision": "allow"})

    def test_relay_handoff_chinese_title_and_safety_rails(self) -> None:
        # 1. Missing handoff fails with code 2
        code, res = relay_handoff.trigger_relay(self.ws, dry_run=True)
        self.assertEqual(code, 2)

        # 2. Auto-generate handoff & infer readable Chinese topic in title
        sent: list[tuple[str, dict, dict]] = []

        def fake_post(url: str, headers: dict, body: dict) -> dict:
            sent.append((url, headers, body))
            return {"conversation": {"id": f"conv-relay-{len(sent)}"}}

        fake_env = {
            "ANTIGRAVITY_LS_ADDRESS": "127.0.0.1:43210",
            "ANTIGRAVITY_CSRF_TOKEN": "tok-abc",
            "ANTIGRAVITY_PROJECT_ID": "proj-1",
            "ANTIGRAVITY_CONVERSATION_ID": self.cid,
        }
        code, res = relay_handoff.trigger_relay(
            self.ws,
            summary="存活率已达 90%",
            rejected="局部调阈值路线已证伪",
            next_action="实现 PrepVM 蒙特卡洛前瞻测试",
            max_relays=2,
            env=fake_env,
            http_post=fake_post,
        )
        self.assertEqual(code, 0)
        self.assertEqual(res["new_conversation_id"], "conv-relay-1")
        self.assertIn("[接力 #1] repo · 实现 PrepVM 蒙特卡洛前瞻测试", res["title"])
        self.assertEqual(sent[0][2]["projectId"], "proj-1")
        self.assertEqual(sent[0][2]["model"], relay_handoff.DEFAULT_FALLBACK_MODEL)

        # 2b. Inheriting exact model from current session transcript.jsonl
        fake_app_data = Path(self.tmp.name) / "appdata"
        tpath = fake_app_data / "brain" / self.cid / ".system_generated" / "logs" / "transcript.jsonl"
        tpath.parent.mkdir(parents=True, exist_ok=True)
        tpath.write_text(
            json.dumps({"type": "PLANNER_RESPONSE", "model": "gemini-4-carbon-high"}) + "\n",
            encoding="utf-8",
        )
        env_with_transcript = dict(fake_env, ANTIGRAVITY_SIDECAR_APP_DATA_DIR=str(fake_app_data))

        # 3. Second relay inherits transcript model & uses explicit Chinese title; third hits max_relays=2 (code 4)
        code2, res2 = relay_handoff.trigger_relay(
            self.ws, title="M4 宏观控制验证", max_relays=2, env=env_with_transcript, http_post=fake_post
        )
        self.assertEqual(code2, 0)
        self.assertEqual(res2["title"], "[接力 #2] repo · M4 宏观控制验证")
        self.assertEqual(sent[1][2]["model"], "gemini-4-carbon-high")

        code3, _ = relay_handoff.trigger_relay(self.ws, max_relays=2, env=fake_env, http_post=fake_post)
        self.assertEqual(code3, 4)

        # 4. Reset clears generation cap; L2 plateau lock blocks relay with code 3
        self.assertEqual(relay_handoff.reset_relay_state(self.ws), 0)
        experiment_gate.record_and_check_gate(
            self.ws, "m4", "src/gov.py", 10.0, {"survival": 50.0}, {"survival": (">=", 75.0)}, emit_stderr=False
        )
        code_locked, _ = relay_handoff.trigger_relay(self.ws, max_relays=2, env=fake_env, http_post=fake_post)
        self.assertEqual(code_locked, 3)

    def test_pre_invocation_relay_chain_aware_prompts(self) -> None:
        log_dir = self.brain_root / self.cid / ".system_generated" / "logs"
        log_dir.mkdir(parents=True)
        (log_dir / "transcript.jsonl").write_text(
            json.dumps({"input_tokens": 10000, "cache_read_tokens": 220000}) + "\n",
            encoding="utf-8",
        )
        state_file = self.ws / ".agents" / ".relay_state.json"
        state_file.parent.mkdir(parents=True, exist_ok=True)

        # Case 1: Active relay session below cap -> directive to run relay_handoff.py, no /compact escape hatch
        state_file.write_text(
            json.dumps({
                "schema_version": "1.0",
                "chain_id": "abc123",
                "relay_count": 3,
                "max_relays": 5,
                "history": [{"generation": 3, "to_cid": self.cid}],
            }),
            encoding="utf-8",
        )
        msg_active = self._run("PreInvocation", now=2000.0)["injectSteps"][0]["systemMessage"]["systemMessage"]
        self.assertIn("自动接力链中（3/5）", msg_active)
        self.assertIn("relay_handoff.py", msg_active)
        self.assertIn("不要停下来让用户手动 /compact", msg_active)

        # Case 2: Relay session at cap -> explicit stop & wait for --reset
        state_file.write_text(
            json.dumps({
                "schema_version": "1.0",
                "chain_id": "abc123",
                "relay_count": 5,
                "max_relays": 5,
                "history": [{"generation": 5, "to_cid": self.cid}],
            }),
            encoding="utf-8",
        )
        msg_cap = self._run("PreInvocation", now=2300.0)["injectSteps"][0]["systemMessage"]["systemMessage"]
        self.assertIn("最大连续上限（5/5）", msg_cap)
        self.assertIn("--reset", msg_cap)


    def test_l3_relay_strategic_audit_on_periodic_and_smoke_only_escape(self) -> None:
        self._write_config({"relay": {"audit_every_n_relays": 2}})
        state_path = self.ws / ".agents" / ".relay_state.json"
        state_path.write_text('{"relay_count": 1}', encoding="utf-8")
        code, periodic = relay_handoff.trigger_relay(self.ws, dry_run=True, next_action="blind micro-patch")
        self.assertEqual(code, 0)
        self.assertTrue(periodic["audit_reasons"][0].startswith("periodic:"))

        self._write_config({"relay": {"audit_on_smoke_only_streak": 2}})
        for tier in ("ceiling", "smoke"):
            experiment_gate.record_and_check_gate(self.ws, "probe", "probe.py", 10, tier=tier, emit_stderr=False)
        code, mixed = relay_handoff.trigger_relay(self.ws, dry_run=True)
        self.assertEqual(code, 0)
        self.assertFalse(mixed["audit_mode"])
        experiment_gate.record_and_check_gate(self.ws, "probe", "probe.py", 10, tier="smoke", emit_stderr=False)
        code, smoke_only = relay_handoff.trigger_relay(self.ws, dry_run=True)
        self.assertEqual(code, 0)
        self.assertTrue(smoke_only["audit_reasons"][0].startswith("smoke-only:"))

        self._write_config({"relay": {"audit_macro_metric": "primary", "audit_macro_window": 2}})
        for value in (9.9, 9.8):
            experiment_gate.record_and_check_gate(self.ws, "probe", "probe.py", value, patience=0, emit_stderr=False)
        code, macro = relay_handoff.trigger_relay(self.ws, dry_run=True)
        self.assertEqual(code, 0)
        self.assertTrue(macro["audit_reasons"][0].startswith("macro-stall:"))

        for result in (periodic, smoke_only, macro):
            self.assertTrue(result["audit_mode"])
            request = result["request"]
            self.assertTrue(request["title"].startswith("[战略审计 #2]"))
            self.assertIn("anti-drift-audit", request["tags"])
            prompt = request["prompt"][0]["text"]
            self.assertIn("DO NOT blindly execute the previous HANDOFF.md micro-patch", prompt)
            self.assertIn("experiments/ledger.jsonl", prompt)
            self.assertIn(".agents/PARALLEL_BOARD.json", prompt)
            self.assertIn(result["audit_reasons"][0], prompt)

    def test_l1_cross_relay_basename_breaker_survives_cid_and_dir_change(self) -> None:
        self._write_config({"thresholds": {"max_cross_relay_patch_cycles": 2}})
        for cid in ("cid1", "cid2"):
            self.cid = cid
            args = {"Path": str(self.brain_root / cid / "scratch" / "core.py")}
            self.assertEqual(self._run("PreToolUse", "edit_file", args)["decision"], "allow")
            self._run("PostToolUse", "edit_file", args)
            self._run("PostToolUse", "run_command", {"CommandLine": "python core.py"})
            self._run("PostToolUse", "read_file", {"Path": str(self.ws / "AGENTS.md")})

        deny = self._run("PreToolUse", "edit_file", args)
        self.assertEqual(deny["decision"], "deny")
        self.assertIn('invoke_subagent(TypeName="research")', deny["reason"])
        self._run("PostToolUse", "invoke_subagent", {"TypeName": "browser"})
        self.assertEqual(self._run("PreToolUse", "edit_file", args)["decision"], "deny")
        self._run("PostToolUse", "invoke_subagent", {"TypeName": "ReSeArCh"})
        self.assertEqual(self._run("PreToolUse", "edit_file", args)["decision"], "allow")

    def test_l1_non_research_subagent_cannot_unlock_l2_lock(self) -> None:
        result = experiment_gate.record_and_check_gate(
            self.ws, "locked", "src/core.py", 10, {"valid": 0}, {"valid": (">=", 1)}, emit_stderr=False,
        )
        self.assertTrue(result.triggered)
        args = {"Path": str(self.ws / "src" / "core.py")}
        self.assertEqual(self._run("PreToolUse", "edit_file", args)["decision"], "deny")
        self._run("PostToolUse", "invoke_subagent", {"TypeName": "browser"})
        self.assertEqual(self._run("PreToolUse", "edit_file", args)["decision"], "deny")
        self._run("PostToolUse", "invoke_subagent", {"TypeName": "research"})
        self.assertEqual(self._run("PreToolUse", "edit_file", args)["decision"], "allow")

    def test_slow_run_streak_soft_reminder_dedup_and_reset(self) -> None:
        from datetime import datetime, timezone
        board = self.ws / ".agents" / "PARALLEL_BOARD.json"
        board.parent.mkdir(parents=True, exist_ok=True)
        t0 = datetime(2026, 12, 6, 12, 0, 0, tzinfo=timezone.utc)
        iso = lambda sec: datetime.fromtimestamp(t0.timestamp() + sec, tz=timezone.utc).isoformat()

        def write_runs(runs: dict) -> None:
            board.write_text(json.dumps({"schema_version": 1, "runs": runs}), encoding="utf-8")

        # 1 slow + 1 fast -> silent
        write_runs({
            "r1": {"run_id": "r1", "status": "DONE", "started_at": iso(0), "finished_at": iso(400)},
            "r2": {"run_id": "r2", "status": "DONE", "started_at": iso(410), "finished_at": iso(500)},
        })
        self.assertEqual(self._run("PreInvocation", now=t0.timestamp() + 520), {})

        # 2 consecutive slow (>300s) -> fires soft reminder once, then deduplicates
        write_runs({
            "r1": {"run_id": "r1", "status": "DONE", "started_at": iso(0), "finished_at": iso(400)},
            "r2": {"run_id": "r2", "status": "DONE", "started_at": iso(410), "finished_at": iso(800)},
        })
        msg = self._run("PreInvocation", now=t0.timestamp() + 820)
        self.assertIn("injectSteps", msg)
        text = msg["injectSteps"][0]["systemMessage"]["systemMessage"]
        self.assertIn("15s", text)
        self.assertIn("r1", text)
        self.assertIn("r2", text)
        # Same pair does not repeat
        self.assertEqual(self._run("PreInvocation", now=t0.timestamp() + 850), {})

        # Stale (>1h old) in a fresh session -> silent
        self.cid = "conv-test-stale"
        self.assertEqual(self._run("PreInvocation", now=t0.timestamp() + 5000), {})

    def test_guardrails_rule8_blocks_bare_scratch_and_protects_harness(self) -> None:
        # 8b: bare execution of scratch/*.py is denied
        bare_cmd = self._payload(
            "PreToolUse", "run_command",
            {"CommandLine": "python scratch/p1_probe.py --full", "NotificationTimeoutSeconds": 60},
        )
        res_bare = guardrails.evaluate_pre_tool_use(bare_cmd)
        self.assertEqual(res_bare["decision"], "deny")
        self.assertIn("research_harness.py", res_bare["reason"])

        # 8b: running through research_harness.py is allowed
        harness_cmd = self._payload(
            "PreToolUse", "run_command",
            {"CommandLine": "python scripts/research_harness.py run --mode smoke --prereg p.json --probe scratch/p1_probe.py", "NotificationTimeoutSeconds": 60},
        )
        self.assertEqual(guardrails.evaluate_pre_tool_use(harness_cmd)["decision"], "allow")

        # 8b: explicit --diag-readonly or non-python file read is allowed
        diag_cmd = self._payload(
            "PreToolUse", "run_command",
            {"CommandLine": "python scratch/diag_fallback.py --diag-readonly", "NotificationTimeoutSeconds": 60},
        )
        self.assertEqual(guardrails.evaluate_pre_tool_use(diag_cmd)["decision"], "allow")
        rg_cmd = self._payload(
            "PreToolUse", "run_command",
            {"CommandLine": "rg -n fallback scratch/p1_probe.py", "NotificationTimeoutSeconds": 60},
        )
        self.assertEqual(guardrails.evaluate_pre_tool_use(rg_cmd)["decision"], "allow")

        # 8a: editing existing PHASE_GATE.json / NICHE_BUDGET.json / research_harness.py is denied
        for rel in (".agents/PHASE_GATE.json", ".agents/NICHE_BUDGET.json", "scripts/research_harness.py"):
            p = self.ws / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text("{}\n", encoding="utf-8")
            res_edit = guardrails.evaluate_pre_tool_use(
                self._payload("PreToolUse", "edit_file", {"Path": str(p)})
            )
            self.assertEqual(res_edit["decision"], "deny")
            res_write = guardrails.evaluate_pre_tool_use(
                self._payload("PreToolUse", "write_file", {"Path": str(p), "Content": "{}"})
            )
            self.assertEqual(res_write["decision"], "deny")

    def test_readonly_audit_streak_non_blocking_calibration_pulse(self) -> None:
        audit_cmd = 'Get-Content brief.md | codex exec -s read-only -m gpt-6.3-astra -c model_reasoning_effort="high" -'
        # R1: below threshold (2) -> silent
        self._run("PostToolUse", "run_command", {"CommandLine": audit_cmd}, now=1000.0)
        self.assertEqual(self._run("PreInvocation", now=1010.0), {})

        # Coding + pytest between R1 and R2 preserves streak
        self._run("PostToolUse", "run_command", {"CommandLine": 'codex exec --full-auto -m gpt-6.3-astra -'}, now=1050.0)
        self._run("PostToolUse", "run_command", {"CommandLine": "pytest -q"}, now=1060.0)
        self.assertEqual(self._run("PreInvocation", now=1070.0), {})

        # R2: fires non-blocking calibration pulse once, then deduplicates
        self._run("PostToolUse", "run_command", {"CommandLine": audit_cmd}, now=1200.0)
        msg = self._run("PreInvocation", now=1210.0)
        self.assertIn("injectSteps", msg)
        text = msg["injectSteps"][0]["systemMessage"]["systemMessage"]
        self.assertIn("2 轮只读审计", text)
        self.assertIn("DIFF_SCOPED_REAUDIT", text)
        self.assertEqual(self._run("PreInvocation", now=1220.0), {})

        # R3: still non-blocking (PreToolUse allow) and fires updated pulse once
        self.assertEqual(
            self._run("PreToolUse", "edit_file", {"Path": str(self.ws / "src" / "a.py")}, now=1250.0)["decision"],
            "allow",
        )
        self._run("PostToolUse", "run_command", {"CommandLine": "codex exec --sandbox=read-only -m gpt-6.3-astra -"}, now=1300.0)
        msg3 = self._run("PreInvocation", now=1310.0)
        self.assertIn("3 轮只读审计", msg3["injectSteps"][0]["systemMessage"]["systemMessage"])

        # Milestone command resets streak cleanly
        self._run("PostToolUse", "run_command", {"CommandLine": "python scripts/research_harness.py run --mode smoke --prereg p.json"}, now=1400.0)
        self._run("PostToolUse", "run_command", {"CommandLine": audit_cmd}, now=1450.0)
        self.assertEqual(self._run("PreInvocation", now=1460.0), {})


if __name__ == "__main__":
    unittest.main(verbosity=2)
