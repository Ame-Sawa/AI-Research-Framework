import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS_DIR))
import guardrails


def main() -> None:
    passed = 0

    def check(name: str, cond: bool) -> None:
        nonlocal passed
        assert cond, f"FAILED: {name}"
        passed += 1

    with tempfile.TemporaryDirectory() as td:
        state_file = Path(td) / "poll_state.json"
        os.environ["GUARDRAILS_POLL_STATE_FILE"] = str(state_file)

        # Rule 1: run_command default timeout injection
        r = guardrails.evaluate_pre_tool_use(
            {"toolCall": {"name": "run_command", "args": {"CommandLine": "echo hi"}}}
        )
        check(
            "R1 inject timeout",
            r["decision"] == "allow"
            and r.get("overwrite", {}).get("NotificationTimeoutSeconds") == 60,
        )

        r = guardrails.evaluate_pre_tool_use(
            {"toolCall": {"name": "run_command", "args": {"CommandLine": "echo hi", "IsDaemon": True}}}
        )
        check("R1 skip daemon", r == {"decision": "allow"})

        # Rule 2: PowerShell SSH $VAR trap
        r = guardrails.evaluate_pre_tool_use(
            {"toolCall": {"name": "run_command", "args": {"CommandLine": 'ssh host "echo $HOME"'}}}
        )
        check("R2 deny ps ssh $VAR", r["decision"] == "deny")

        r = guardrails.evaluate_pre_tool_use(
            {"toolCall": {"name": "run_command", "args": {"CommandLine": "ssh host 'echo $HOME'"}}}
        )
        check("R2 allow single-quoted ssh", r["decision"] == "allow")

        # Rule 3: bare git grep
        r = guardrails.evaluate_pre_tool_use(
            {"toolCall": {"name": "run_command", "args": {"CommandLine": "git grep foo"}}}
        )
        check("R3 deny bare git grep", r["decision"] == "deny")

        r = guardrails.evaluate_pre_tool_use(
            {"toolCall": {"name": "run_command", "args": {"CommandLine": "git grep --untracked foo"}}}
        )
        check("R3 allow git grep --untracked", r["decision"] == "allow")

        # Rule 4: kb/raw readonly
        r = guardrails.evaluate_pre_tool_use(
            {"toolCall": {"name": "edit_file", "args": {"Path": "docs/kb/raw/a.md"}}}
        )
        check("R4 deny edit kb/raw", r["decision"] == "deny")

        # Rule 5: large write_file
        r = guardrails.evaluate_pre_tool_use(
            {"toolCall": {"name": "write_file", "args": {"Path": "a.txt", "Content": "x" * 13000}}}
        )
        check("R5 deny >12KB", r["decision"] == "deny")

        # Rule 6: manage_task(status) anti-busy-polling
        base_payload = {
            "conversationId": "conv-1",
            "toolCall": {
                "name": "manage_task",
                "args": {"Action": "status", "TaskId": "conv-1/task-4115"},
            },
        }
        r1 = guardrails.evaluate_pre_tool_use(base_payload, now=1000.0)
        r2 = guardrails.evaluate_pre_tool_use(base_payload, now=1007.0)
        r3 = guardrails.evaluate_pre_tool_use(base_payload, now=1014.0)
        check("R6 1st poll allow", r1["decision"] == "allow")
        check("R6 2nd poll allow", r2["decision"] == "allow")
        check("R6 3rd poll within 45s deny", r3["decision"] == "deny" and "忙等轮询熔断" in r3["reason"])

        # Different Action (kill / list) must still be allowed immediately
        r_kill = guardrails.evaluate_pre_tool_use(
            {
                "conversationId": "conv-1",
                "toolCall": {
                    "name": "manage_task",
                    "args": {"Action": "kill", "TaskId": "conv-1/task-4115"},
                },
            },
            now=1015.0,
        )
        check("R6 kill always allowed", r_kill["decision"] == "allow")

        r_list = guardrails.evaluate_pre_tool_use(
            {
                "conversationId": "conv-1",
                "toolCall": {"name": "manage_task", "args": {"Action": "list"}},
            },
            now=1015.0,
        )
        check("R6 list always allowed", r_list["decision"] == "allow")

        # Different TaskId must still be allowed
        r_other = guardrails.evaluate_pre_tool_use(
            {
                "conversationId": "conv-1",
                "toolCall": {
                    "name": "manage_task",
                    "args": {"Action": "status", "TaskId": "conv-1/task-9999"},
                },
            },
            now=1016.0,
        )
        check("R6 different TaskId allowed", r_other["decision"] == "allow")

        # After 45s cooldown, polling original task is allowed again
        r_after = guardrails.evaluate_pre_tool_use(base_payload, now=1060.0)
        check("R6 allowed after 45s window", r_after["decision"] == "allow")

        # End-to-end CLI stdin/stdout test
        env = dict(os.environ)
        env["GUARDRAILS_POLL_STATE_FILE"] = str(Path(td) / "e2e_poll.json")
        e2e_in = json.dumps(
            {
                "hookEventName": "PreToolUse",
                "conversationId": "conv-e2e",
                "toolCall": {
                    "name": "manage_task",
                    "args": {"Action": "status", "TaskId": "conv-e2e/task-1"},
                },
            }
        )
        outs = []
        for _ in range(3):
            p = subprocess.run(
                [sys.executable, "-X", "utf8", str(SCRIPTS_DIR / "guardrails.py")],
                input=e2e_in,
                text=True,
                capture_output=True,
                env=env,
                check=True,
            )
            outs.append(json.loads(p.stdout)["decision"])
        check("R6 E2E CLI allow,allow,deny", outs == ["allow", "allow", "deny"])

    print(f"ALL {passed} GUARDRAILS TESTS PASSED!")


if __name__ == "__main__":
    main()
