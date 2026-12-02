#!/usr/bin/env bash
set -euo pipefail

export PYTHONUNBUFFERED=1

WORK_DIR="/home/agent/workspace"
LOG_DIR="$WORK_DIR/output/logs"
RUN_LOG="$LOG_DIR/pipeline_run.log"
ERR_LOG="$LOG_DIR/runtime_error.log"

rm -rf "$LOG_DIR"
mkdir -p "$LOG_DIR"

echo "[SBX] 依存パッケージを同期します..."
command -v uv >/dev/null || pip install --break-system-packages --quiet uv
[ -d /tmp/venv ] || uv venv /tmp/venv --quiet
uv pip install --python /tmp/venv/bin/python --quiet -r "$WORK_DIR/pipeline/pyproject.toml"

echo "[SBX] 許可ライブラリ・Linter を設定ファイルから同期します..."
/tmp/venv/bin/python - "$WORK_DIR" <<'PY'
import sys
from pathlib import Path
import yaml

root = Path(sys.argv[1])
pkgs: list[str] = []

lib_path = root / "config" / "allowed_libraries.yaml"
if lib_path.exists():
    cfg = yaml.safe_load(lib_path.read_text(encoding="utf-8")) or {}
    for section in ("external_libraries", "dev_libraries"):
        for meta in (cfg.get(section) or {}).values():
            if isinstance(meta, dict) and meta.get("package"):
                pkgs.append(str(meta["package"]).strip())

lint_path = root / "config" / "linters.yaml"
if lint_path.exists():
    cfg = yaml.safe_load(lint_path.read_text(encoding="utf-8")) or {}
    py_linters = ((cfg.get("languages") or {}).get("python") or {}).get("linters") or {}
    for meta in py_linters.values():
        if isinstance(meta, dict) and meta.get("enabled", True) and meta.get("package"):
            pkgs.append(str(meta["package"]).strip())

unique_pkgs = [p for p in dict.fromkeys(pkgs) if p]
Path("/tmp/target_reqs.txt").write_text("\n".join(unique_pkgs) + "\n", encoding="utf-8")
PY

if [ -s /tmp/target_reqs.txt ]; then
    uv pip install --python /tmp/venv/bin/python --quiet -r /tmp/target_reqs.txt
fi

echo "[SBX] パイプラインを実行します (mode=${RUN_MODE:-resume})..."
set +e
/tmp/venv/bin/python -u "$WORK_DIR/pipeline/main.py" --mode "${RUN_MODE:-resume}" 2> "$ERR_LOG" | tee "$RUN_LOG"
EXIT_CODE=${PIPESTATUS[0]}
set -e

if [ -s "$ERR_LOG" ]; then
    cat "$ERR_LOG" >&2
fi

exit "$EXIT_CODE"