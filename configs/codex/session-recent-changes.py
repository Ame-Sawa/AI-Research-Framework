#!/usr/bin/env python3
"""Inject recent workspace notes into a Codex SessionStart event."""
import json
import re
import sys
from pathlib import Path

HEADING = (
    "Recent workspace handoff notes (.agents/RECENT_CHANGES.md). "
    "Treat these as historical context and verify relevant facts before acting."
)
ENTRY = re.compile(r"^\s*-\s+\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}\s*\|")


def main():
    try:
        cwd = json.load(sys.stdin.buffer).get("cwd")
        if not isinstance(cwd, str) or not cwd.strip():
            return
        entries = []
        with (Path(cwd) / ".agents" / "RECENT_CHANGES.md").open(encoding="utf-8") as notes:
            for line in notes:
                if ENTRY.match(line):
                    entries.append(line.rstrip("\r\n"))
                    if len(entries) == 15:
                        break
        if entries:
            output = {"hookSpecificOutput": {
                "hookEventName": "SessionStart",
                "additionalContext": "\n".join([HEADING, *entries]),
            }}
            line = json.dumps(output, ensure_ascii=False, separators=(",", ":"))
            sys.stdout.buffer.write((line + "\n").encode("utf-8"))
    except Exception:
        return


if __name__ == "__main__":
    main()
