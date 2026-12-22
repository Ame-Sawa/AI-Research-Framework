#!/usr/bin/env bash
set -euo pipefail

TARGET="${HOME}/.codex/skills"
antigravity="$HOME/.gemini/config"
codex="$HOME/.codex"
opencode="$HOME/.config/opencode"
hooks=false rules=false codex_hook=false open_code=false sidecars=false force=false

while [[ $# -gt 0 ]]; do
  case "$1" in
    --bootstrap) hooks=true rules=true codex_hook=true open_code=true sidecars=true; shift ;;
    --with-hooks) hooks=true; shift ;;
    --with-rules) rules=true; shift ;;
    --with-codex-hook) codex_hook=true; shift ;;
    --with-opencode) open_code=true; shift ;;
    --with-sidecars) sidecars=true; shift ;;
    --force-rules) force=true; shift ;;
    --antigravity-config-dir) antigravity="${2:?Missing directory}"; shift 2 ;;
    --codex-config-dir) codex="${2:?Missing directory}"; shift 2 ;;
    --opencode-config-dir) opencode="${2:?Missing directory}"; shift 2 ;;
    -t|--target)
      TARGET="${2:?Missing target}"
      shift 2
      ;;
    *)
      echo "Unknown option: $1" >&2
      echo "Usage: $0 [--target <dir>] [--bootstrap] [--with-{hooks,rules,codex-hook,opencode,sidecars}] [--force-rules]" >&2
      exit 1
      ;;
  esac
done

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SOURCE_ROOT="${REPO_ROOT}/skills"

if [[ ! -d "${SOURCE_ROOT}" ]]; then
  echo "Source skills directory not found: ${SOURCE_ROOT}" >&2
  exit 1
fi

mkdir -p "${TARGET}"
if [[ "$TARGET" -ef "$SOURCE_ROOT" ]]; then
  echo "Target cannot be the source skills directory" >&2
  exit 1
fi

count=0
for skill_dir in "${SOURCE_ROOT}"/*/; do
  [[ -d "${skill_dir}" ]] || continue
  name="$(basename "${skill_dir}")"
  dest="${TARGET}/${name}"
  rm -rf "${dest}"
  cp -R "${skill_dir%/}" "${dest}"
  echo "[OK] Installed ${name} -> ${dest}"
  count=$((count + 1))
done

install_config_file() {
  local file="$2/${1##*/}"
  mkdir -p "$2"
  if [[ -e "$file" ]]; then
    if ! "$force"; then
      echo "[SKIP] $file exists. Use --force-rules to replace it."
      return 0
    fi
    cp -p "$file" "$file.bak"
  fi
  cp "$REPO_ROOT/configs/$1" "$file"
  echo "[OK] Installed $file"
}

if "$hooks" || "$codex_hook" || "$sidecars"; then
  python_cmd=python3
  python3 -V >/dev/null 2>&1 || python_cmd=python
fi
if "$hooks"; then
  "$python_cmd" -X utf8 "$TARGET/anti-drift-harness/scripts/install_hooks.py" install --config-dir "$antigravity"
fi
if "$rules"; then
  install_config_file antigravity/GEMINI.md "$antigravity"
  install_config_file codex/AGENTS.md "$codex"
fi
if "$codex_hook"; then
  "$python_cmd" -X utf8 "$REPO_ROOT/configs/codex/install_hook.py" "$codex"
fi
if "$open_code"; then
  install_config_file opencode/AGENTS.md "$opencode"
  install_config_file opencode/opencode.jsonc "$opencode"
fi
if "$sidecars"; then
  "$python_cmd" -X utf8 "$REPO_ROOT/sidecars/context-meter/install_sidecar.py" --config-dir "$antigravity"
fi

echo ""
echo "Done. Synced ${count} skills to ${TARGET}"
