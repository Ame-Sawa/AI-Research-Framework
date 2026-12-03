#!/usr/bin/env bash
set -euo pipefail

TARGET="${HOME}/.codex/skills"

while [[ $# -gt 0 ]]; do
  case "$1" in
    -t|--target)
      TARGET="$2"
      shift 2
      ;;
    *)
      echo "Unknown option: $1" >&2
      echo "Usage: $0 [--target <dir>]" >&2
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

echo ""
echo "Done. Synced ${count} skills to ${TARGET}"
