#!/usr/bin/env bash
set -euo pipefail

# dsh-memgraph v2 Linux/macOS 100% Offline Installer for DeepSeek Harness (dsh)
PROFILE="desktop"
PYTHON_BIN=""
DSH_BIN=""
DSH_HOME_DIR="${DSH_HOME:-$HOME/.dsh}"
SKIP_PIP=0
SKIP_SYNC=0

while [[ $# -gt 0 ]]; do
  case "$1" in
    --profile) PROFILE="$2"; shift 2 ;;
    --python) PYTHON_BIN="$2"; shift 2 ;;
    --dsh-bin) DSH_BIN="$2"; shift 2 ;;
    --dsh-home) DSH_HOME_DIR="$2"; shift 2 ;;
    --skip-pip) SKIP_PIP=1; shift ;;
    --skip-sync) SKIP_SYNC=1; shift ;;
    *) echo "Unknown option: $1" >&2; exit 1 ;;
  esac
done

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BUNDLE_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
PLUGIN_DIR="$BUNDLE_ROOT/integrations/dsh-sidebar-ui"
DATA_DIR="$BUNDLE_ROOT/data"
CONFIG_PATH="$DATA_DIR/dsh-memgraph.config.json"

if [[ -z "$DSH_BIN" ]]; then
  DSH_BIN="$(command -v dsh 2>/dev/null || true)"
fi

if [[ -z "$PYTHON_BIN" ]]; then
  for cand in \
    "$BUNDLE_ROOT/runtime/python/bin/python3" \
    "$DSH_HOME_DIR/dsh-runtimes/dsh-primary-runtime/dependencies/python/bin/python3" \
    python3.14 python3.13 python3.12 python3 python; do
    if [[ -x "$cand" ]]; then
      PYTHON_BIN="$cand"
      break
    elif command -v "$cand" >/dev/null 2>&1; then
      PYTHON_BIN="$(command -v "$cand")"
      break
    fi
  done
fi
if [[ -z "$PYTHON_BIN" ]]; then
  echo "Error: Python 3.10+ not found. Pass --python /path/to/python3." >&2
  exit 1
fi

echo "=== dsh-memgraph v2 Offline Installer ==="
echo "Bundle Root : $BUNDLE_ROOT"
echo "Python      : $PYTHON_BIN ($($PYTHON_BIN -c 'import sys; print(".".join(map(str, sys.version_info[:3])))'))"
echo "DSH Home    : $DSH_HOME_DIR"
echo "DSH Profile : $PROFILE"

if [[ "$SKIP_PIP" -eq 0 ]]; then
  WHL_FILE="$(ls "$BUNDLE_ROOT"/dsh_memgraph-*.whl 2>/dev/null | head -n 1 || true)"
  if [[ -n "$WHL_FILE" ]]; then
    echo "[1/4] Installing pure-Python wheel offline: $(basename "$WHL_FILE")"
    "$PYTHON_BIN" -m pip install --no-index --no-deps --force-reinstall "$WHL_FILE" >/dev/null 2>&1 || \
      echo "      pip offline install skipped; falling back to portable PYTHONPATH mode."
  fi
fi

mkdir -p "$DATA_DIR"
if [[ ! -f "$CONFIG_PATH" ]]; then
  "$PYTHON_BIN" - "$CONFIG_PATH" "$DSH_HOME_DIR/sessions" "$DATA_DIR" "$BUNDLE_ROOT" <<'PY'
import json, sys
cfg_path, raw_dir, data_dir, bundle_root = sys.argv[1:5]
cfg = {
    "raw_memory_dir": raw_dir,
    "plugin_data_dir": data_dir,
    "db_filename": "memgraph_v2.sqlite3",
    "embedding": {"enabled": False, "local_fallback": True},
    "directory": {"watch_roots": [bundle_root], "ingest_git_commits": True},
    "arbitration": {"use_llm_for_ambiguous": False},
    "daemon": {"host": "127.0.0.1", "port": 18765},
}
with open(cfg_path, "w", encoding="utf-8") as f:
    json.dump(cfg, f, ensure_ascii=False, indent=2)
PY
  echo "[2/4] Created self-contained config: $CONFIG_PATH"
else
  echo "[2/4] Keeping existing config: $CONFIG_PATH"
fi

if [[ -z "$DSH_BIN" ]]; then
  DSH_BIN="$(command -v dsh 2>/dev/null || true)"
fi
if [[ -n "$DSH_BIN" ]]; then
  echo "[3/4] Linking plugin into DSH profile '$PROFILE'..."
  "$DSH_BIN" plugin --profile "$PROFILE" remove "@dsh-memgraph/dsh-sidebar-ui" >/dev/null 2>&1 || true
  "$DSH_BIN" plugin --profile "$PROFILE" add "link:$PLUGIN_DIR"
else
  echo "[3/4] Warning: 'dsh' not found on PATH. Run manually:"
  echo "      dsh plugin --profile $PROFILE add \"link:$PLUGIN_DIR\""
fi

export PYTHONPATH="$BUNDLE_ROOT/src${PYTHONPATH:+:$PYTHONPATH}"
if [[ "$SKIP_SYNC" -eq 0 ]]; then
  echo "[4/4] Running initial offline sync & stats check..."
  "$PYTHON_BIN" -m dsh_memgraph --config "$CONFIG_PATH" sync >/dev/null
fi
"$PYTHON_BIN" -m dsh_memgraph --config "$CONFIG_PATH" stats
echo ""
echo "Offline installation complete! Restart DeepSeek Harness to load the plugin."
