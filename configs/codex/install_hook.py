"""Install the Codex SessionStart script and merge its registration."""
import json
import os
import re
import shutil
import sys
from pathlib import Path


def install(root):
    root.mkdir(parents=True, exist_ok=True)
    path = root / "hooks.json"
    data = json.loads(path.read_text(encoding="utf-8-sig")) if path.exists() else {}
    groups = data.setdefault("hooks", {}).setdefault("SessionStart", [])
    script = root / "session-recent-changes.py"
    python = "python" if os.name == "nt" or not shutil.which("python3") else "python3"
    command = f'{python} -X utf8 "{script.as_posix()}"'
    for group in groups:
        for hook in group.get("hooks", []):
            existing = hook.get("command", "").replace("\\", "/")
            if re.search(r"""(?:^|[/\s"'])session-recent-changes\.py["']?\s*$""", existing):
                hook["command"] = command
                break
        else:
            continue
        break
    else:
        groups.append({"hooks": [{"type": "command", "command": command, "timeout": 5}]})

    shutil.copy2(Path(__file__).with_name(script.name), script)
    if path.exists():
        shutil.copy2(path, root / "hooks.json.bak")
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"[OK] Registered {script} in {path}")


if __name__ == "__main__":
    install(Path(sys.argv[1]).expanduser().resolve())
