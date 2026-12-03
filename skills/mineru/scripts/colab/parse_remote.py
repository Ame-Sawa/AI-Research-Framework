"""Install and run the stateless MinerU CLI inside a Colab runtime."""

import json
import os
from pathlib import Path
import subprocess
import sys


STATUS = Path("/content/mineru-status.json")
WORKER = Path("/content/mineru-worker.py")


def set_status(state, error=None):
    pending = STATUS.with_suffix(".tmp")
    pending.write_text(json.dumps({"state": state, "error": error}), encoding="utf-8")
    pending.replace(STATUS)


def start_background():
    set_status("running")
    with open("/content/mineru-worker.log", "w", encoding="utf-8") as log:
        subprocess.Popen(
            [sys.executable, str(WORKER)],
            env=os.environ | {"MINERU_COLAB_MODE": "worker"},
            stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
            start_new_session=True,
        )


def run_background():
    try:
        main()
    except Exception as exc:
        set_status("failed", str(exc))
        raise
    set_status("completed")


def main():
    source = Path(os.environ["MINERU_COLAB_INPUT"])
    if not source.is_file():
        raise FileNotFoundError(source)

    packages = Path("/content/mineru-packages")
    run([sys.executable, "-m", "pip", "install", "--quiet", "--target", str(packages), "mineru==4.2.3"])
    env = os.environ | {"PYTHONPATH": str(packages)}

    output = Path("/content/mineru-result.zip")
    command = [
        sys.executable, str(packages / "bin/mineru-kit"), "parse", str(source),
        "--format", "zip", "--output", str(output),
    ]
    tier = os.environ["MINERU_COLAB_TIER"]
    if tier != "auto":
        command.extend(["--tier", tier])
    run(command, env=env)
    if not output.is_file():
        raise FileNotFoundError(output)


def run(command, *, env=None):
    result = subprocess.run(command, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    if result.returncode:
        raise RuntimeError(result.stdout[-6000:])


if __name__ == "__main__":
    mode = os.environ.get("MINERU_COLAB_MODE")
    if mode == "start":
        start_background()
    elif mode == "worker":
        run_background()
    else:
        main()
