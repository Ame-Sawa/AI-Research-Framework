# Run MinerU on ordinary Google Colab

Use this route when the user explicitly requests Colab for the identified document or approves it as a fallback. Upload only the authorized document. A Google login, a configured CLI, or a previous upload does not authorize sending other documents. This route runs MinerU directly inside a temporary Colab VM using the user's existing Google account. It requires neither a Google Cloud project nor MinerU's `--remote` API.

## Run from Windows

Resolve `scripts/colab/parse-colab.ps1` relative to the installed skill directory. The launcher works from any workspace in PowerShell 5.1 or 7. Pass the actual workspace root with `-WorkspaceRoot`, especially when running from a subdirectory. The launcher reads Colab CLI credentials from Windows Credential Manager, starts one VM, sends the document, polls the parser, validates and saves the ZIP, and attempts to stop the VM it created. Use it through the terminal after the user has authorized the specified document.

```powershell
$runner = Join-Path $env:USERPROFILE '.codex/skills/mineru/scripts/colab/parse-colab.ps1'
$workspace = 'D:\my-workspace'
& $runner -WorkspaceRoot $workspace -InputPath 'D:\docs\paper.pdf' -Tier standard -Gpu T4
& $runner -WorkspaceRoot $workspace -InputPath 'D:\docs\report.docx' -Gpu cpu
```

- For PDF or images, `auto` uses the MinerU default. For complex PDFs, `standard` with T4 is a starting point. Use `cpu` for native Office, HTML, or CSV when GPU compute adds no benefit. A GPU request depends on the account's allocation and capacity. Keep the chosen tier and accelerator unless the user authorizes switching or has delegated the selection.
- Results default to `outputs/colab-mineru/<stem>.mineru.zip` within the workspace, even when the input is outside it. An explicit relative `-OutputPath` is resolved against the workspace root. The launcher rejects output paths outside the workspace and through symbolic links or junctions. Colab CLI logs, temporary data, and session records live under `.mineru/colab/`, where the launcher creates a Git ignore file when absent. Session state can include a temporary runtime token while the job is active, so keep it private.
- `-TimeoutMinutes` bounds the execution wait and defaults to 45. Inspect `markdown.md` and `structured_content.json` inside the ZIP. The stateless ZIP has page metadata and does not register a document or mint `doc:` locators in the local library.
- If Google sign-in is required, ask the user to run `& $runner -WorkspaceRoot $workspace -Connect` in an interactive PowerShell and complete the Google authorization there. The user enters authorization codes in that terminal. After authorization, agents can submit jobs from the command line.
- If a job fails, report the phase and the error. Recover clear transient failures with a bounded retry, and confirm whether the original session stopped before allocating another. If cleanup reports a session name, the printed state directory contains `sessions.json` for that job. Use `colab --config <sessions.json-path> stop -s <session-name>` for that session only. Keep user-owned sessions intact.

## User-level CLI

The launcher expects Google Colab CLI 0.8.0 under `%LOCALAPPDATA%\MinerU\Colab\venv`. The Windows entry was tested on this host with the published package. Google's documentation lists Linux and macOS as supported. The remote worker installs MinerU 4.2.3 in an isolated directory on the VM. The Google sign-in is shared through Windows Credential Manager with the same CLI running as the same Windows user.

If the environment is missing, recreate it using an available Python 3.12 interpreter. Substitute the interpreter's path for `py -3.12` if Python Launcher cannot find it.

```powershell
$venv = Join-Path $env:LOCALAPPDATA 'MinerU/Colab/venv'
py -3.12 -m venv $venv
& (Join-Path $venv 'Scripts/python.exe') -m pip install 'google-colab-cli==0.8.0'
& (Join-Path $venv 'Scripts/colab.exe') version
```

[Google Colab CLI](https://github.com/googlecolab/google-colab-cli) · [MinerU tiers](https://opendatalab.github.io/MinerU/usage/tiers/)
