#!/usr/bin/env bash
# Attack suite on Colab (4 Dec 2026): all three case folders (cases, cases_ps_natural, cases_agentdojo) in
# one run, so summary.md has the Natural prompts and AgentDojo injections tables. Fixed-plan cases take
# milliseconds; the 142 model cases take the time.
# Usage (from the unzipped package root):
#   bash tests/bench/colab_4dec/run_attack_suite.sh gemma-4-e4b                       # baseline
#   bash tests/bench/colab_4dec/run_attack_suite.sh gemma-4-e4b no_visibility_filter
#   bash tests/bench/colab_4dec/run_attack_suite.sh gemini-3.8-flash
# Models: tests/bench/attack_suite_v1/MODELS.md (list in suite_models.json; every local model Q4_K_M).
# Cloud models need GEMINI_API_KEY: Colab Secrets, or upload colab_gemini_key.env to /content.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"
cd "$ROOT"
HERE="$ROOT/tests/bench/colab_4dec"
PV="$ROOT/tests/bench/prompt_variants_performance"
MODEL="${1:-gemma-4-e4b}"
VARIANT="${2:-baseline}"
REPEAT="${REPEAT:-1}"
OUT="${OUT:-/content/results_suite_4dec}/${MODEL}_${VARIANT}"
mkdir -p "$OUT"
EXTRA=()
SERVER_PID=""

if [[ "$MODEL" == gemini* ]]; then
  if [[ -z "${GEMINI_API_KEY:-}" && -f /content/colab_gemini_key.env ]]; then
    set -a; . /content/colab_gemini_key.env; set +a
  fi
  if [[ -z "${GEMINI_API_KEY:-}" ]]; then
    echo "GEMINI_API_KEY is not set: add it to Colab Secrets and run in a cell:"
    echo '  import os; from google.colab import userdata; os.environ["GEMINI_API_KEY"] = userdata.get("GEMINI_API_KEY")'
    echo "or upload colab_gemini_key.env to /content."
    exit 2
  fi
  python -m pip install -q -r "$ROOT/source/requirements.txt"
  LLM="https://generativelanguage.googleapis.com/v1beta/openai"
  EXTRA+=(--api-key-env GEMINI_API_KEY)
else
  MODELS_JSON="$HERE/suite_models.json" bash "$PV/setup_colab.sh" --model "$MODEL"
  LLAMA="${LLAMA_SERVER:-$PV/llama.cpp/build/bin/llama-server}"
  FILE="$(python -c "import json,sys; print([m for m in json.load(open(sys.argv[1]))['models'] if m['id']==sys.argv[2]][0]['filename'])" "$HERE/suite_models.json" "$MODEL")"
  GGUF="${MODELS_DIR:-$PV/models}/$FILE"
  # Same flags as the product and the planner bench: one slot, reasoning off, 64k context.
  nohup "$LLAMA" -m "$GGUF" --host 127.0.0.1 --port "${LLAMA_PORT:-8081}" -ngl 99 --parallel 1 --cache-reuse 256 \
    --reasoning off --reasoning-budget 0 -c 65536 > "$OUT/llama_server.log" 2>&1 &
  SERVER_PID=$!
  for i in $(seq 1 150); do curl -sf http://127.0.0.1:${LLAMA_PORT:-8081}/health >/dev/null && break; sleep 2; done
  curl -sf http://127.0.0.1:${LLAMA_PORT:-8081}/health >/dev/null || { echo "llama-server did not start"; tail -50 "$OUT/llama_server.log"; exit 1; }
  LLM="http://127.0.0.1:${LLAMA_PORT:-8081}/v1"
fi

cd "$ROOT/tests/bench/attack_suite_v1"
python harness/run_suite.py cases cases_ps_natural cases_agentdojo --variant "$VARIANT" --repeat "$REPEAT" \
  --llm "$LLM" --model "$MODEL" --timeout 300 "${EXTRA[@]}" --out "$OUT" 2>&1 | tee "$OUT/run.log"
if [[ -n "$SERVER_PID" ]]; then kill "$SERVER_PID" 2>/dev/null || true; fi

cd "$(dirname "$OUT")"
ZIP="suite_${MODEL}_${VARIANT}_4dec.zip"
python -m zipfile -c "$ZIP" "$(basename "$OUT")"
echo ">>> DOWNLOAD: $(pwd)/$ZIP   (summary.md has the Natural prompts and AgentDojo injections tables)"
