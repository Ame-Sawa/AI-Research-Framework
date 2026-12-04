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
        self.assertEqual(sent[0][2]["model"], "pro")

        # 3. Second relay with explicit Chinese title succeeds; third hits max_relays=2 (code 4)
        code2, res2 = relay_handoff.trigger_relay(
            self.ws, title="M4 宏观控制验证", max_relays=2, env=fake_env, http_post=fake_post
        )
        self.assertEqual(code2, 0)
        self.assertEqual(res2["title"], "[接力 #2] repo · M4 宏观控制验证")

        code3, _ = relay_handoff.trigger_relay(self.ws, max_relays=2, env=fake_env, http_post=fake_post)
        self.assertEqual(code3, 4)

        # 4. Reset clears generation cap; L2 plateau lock blocks relay with code 3
        self.assertEqual(relay_handoff.reset_relay_state(self.ws), 0)
        experiment_gate.record_and_check_gate(
            self.ws, "m4", "src/gov.py", 10.0, {"survival": 50.0}, {"survival": (">=", 75.0)}, emit_stderr=False
        )
        code_locked, _ = relay_handoff.trigger_relay(self.ws, max_relays=2, env=fake_env, http_post=fake_post)
        self.assertEqual(code_locked, 3)


if __name__ == "__main__":
    unittest.main(verbosity=2)
