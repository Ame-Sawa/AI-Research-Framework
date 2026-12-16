import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
CODEX = HERE.parents[2] / "configs/codex/session-recent-changes.py"


class HookTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.notes = self.root / ".agents/RECENT_CHANGES.md"
        self.notes.parent.mkdir()
        self.payload = json.dumps({"cwd": tmp.name})

    def invoke(self, script, *args, raw="", code=0):
        p = subprocess.run([sys.executable, "-X", "utf8", script, *args],
                           input=raw, capture_output=True, encoding="utf-8")
        self.assertEqual(p.returncode, code, p.stderr + p.stdout)
        self.assertEqual(p.stderr, "")
        return p.stdout

    def cli(self, action, *args, code=0):
        return self.invoke(HERE / "install_hooks.py", action, "--config-dir",
                           self.root, *args, code=code)

    def test_lifecycle(self):
        path = self.root / "hooks.json"
        original = {"other": {"SessionStart": []}}
        path.write_text(json.dumps(original), encoding="utf-8")
        self.cli("install")
        self.assertEqual(json.loads((self.root / "hooks.json.bak").read_bytes()), original)
        data = json.loads(path.read_bytes())
        self.assertEqual(data["other"], original["other"])
        self.assertEqual(set(data["cross-session-sync"]),
                         {"SessionStart", "PostToolUse", "PreInvocation"})
        self.cli("install")
        self.assertEqual(data, json.loads(path.read_bytes()))
        status = json.loads(self.cli("status"))
        self.assertTrue(status["session_sync_registered"])
        self.assertEqual(status["session_sync_source_sha256"], status["session_sync_installed_sha256"])
        self.cli("uninstall")
        self.assertEqual(json.loads(path.read_bytes()), original)
        self.assertFalse(list((self.root / "hooks").iterdir()))
        self.cli("status", code=1)

    def test_opt_out(self):
        self.cli("install", "--no-session-sync")
        status = json.loads(self.cli("status", "--no-session-sync"))
        self.assertFalse(status["session_sync_installed"])
        self.assertFalse(status["session_sync_registered"])
        self.cli("status", code=1)

    def test_sync(self):
        self.cli("install")
        self.notes.write_text("- 2026-12-01 12:34 | handoff", encoding="utf-8")

        def event(name, cid="reader", **extra):
            raw = json.dumps(dict(cwd=str(self.root), hookEventName=name,
                                  conversationId=cid, **extra))
            return self.invoke(self.root / "hooks/session_sync.py", raw=raw)

        self.assertIn("handoff", event("SessionStart"))
        event("PostToolUse", "writer", toolCall={"args": {"path": "example.py"}})
        self.assertIn("example.py", event("PreInvocation"))
        self.assertEqual(json.loads(event("PreInvocation")), {})

    def test_codex(self):
        for raw in (self.payload, "", "{", "{}", "null"):
            self.assertEqual(self.invoke(CODEX, raw=raw), "")
        rows = [f"- 2026-12-01 12:34 | 记录{i}" for i in range(18)]
        self.notes.write_text("\n- invalid\n".join(rows), encoding="utf-8")
        out = self.invoke(CODEX, raw=self.payload)
        self.assertEqual(len(out.splitlines()), 1)
        self.assertIn("记录", out)
        result = json.loads(out)["hookSpecificOutput"]
        self.assertEqual(result["hookEventName"], "SessionStart")
        self.assertEqual(result["additionalContext"].splitlines()[1:], rows[:15])


if __name__ == "__main__":
    unittest.main()
