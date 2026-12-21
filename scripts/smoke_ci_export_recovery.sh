#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
: "${TMPDIR:?请先将 TMPDIR 设置为仓库外的临时目录}"

exec python "$ROOT/scripts/smoke_captioncut_install_export_recovery.py"
