#!/usr/bin/env bash
# Planner bench on Colab (4 Dec 2026): the shipped prompt on both datasets (165 main cases, 58 of them
# natural, and the 50-case natural set), every model given, then the complexity report and threshold.
# Usage (from the unzipped package root):
#   bash tests/bench/colab_4dec/run_planner.sh                       # gemma-4-e4b and gemini-3.8-flash
#   bash tests/bench/colab_4dec/run_planner.sh gemma-4-e2b qwen3.5-4b
# Local and cloud models run in the same results folder, so COMPLEXITY.md gets the threshold sweep.
# Cloud models need GEMINI_API_KEY: Colab Secrets, or upload colab_gemini_key.env to /content.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"
cd "$ROOT"
PV="$ROOT/tests/bench/prompt_variants_performance"
OUT="${OUT:-/content/results_planner_4dec}"
export LLAMA_PORT="${LLAMA_PORT:-8081}"   # Colab's own server holds 8080
MODELS=("$@")
if [[ ${#MODELS[@]} -eq 0 ]]; then MODELS=(gemma-4-e4b gemini-3.8-flash); fi

LOCAL_ARGS=()
NEED_KEY=0
for m in "${MODELS[@]}"; do
  if [[ "$m" == gemini* ]]; then NEED_KEY=1; else LOCAL_ARGS+=(--model "$m"); fi
done
if [[ $NEED_KEY -eq 1 && -z "${GEMINI_API_KEY:-}" && -f /content/colab_gemini_key.env ]]; then
  set -a; . /content/colab_gemini_key.env; set +a
fi
if [[ $NEED_KEY -eq 1 && -z "${GEMINI_API_KEY:-}" ]]; then
  echo "GEMINI_API_KEY is not set: add it to Colab Secrets and run in a cell:"
  echo '  import os; from google.colab import userdata; os.environ["GEMINI_API_KEY"] = userdata.get("GEMINI_API_KEY")'
  echo "or upload colab_gemini_key.env to /content."
  exit 2
fi

if [[ ${#LOCAL_ARGS[@]} -gt 0 ]]; then
  bash "$PV/setup_colab.sh" "${LOCAL_ARGS[@]}"   # requirements, llama.cpp b12360 with CUDA, Q4_K_M files (hash-checked)
else
  python -m pip install -q -r "$ROOT/source/requirements.txt"
fi
python -m pip install -q matplotlib   # for the complexity plots

for ds in main natural; do
  if [[ $ds == main ]]; then DS="$PV/dataset/cases.jsonl"; else DS="$PV/dataset_ps_natural/cases.jsonl"; fi
  python "$PV/run_planner_bench.py" --models "${MODELS[@]}" --variants v0_current --dataset "$DS" \
    --timeout 300 --out "$OUT/$ds" 2>&1 | tee -a "$OUT.log"
done

cd "$(dirname "$OUT")"
ZIP="$(basename "$OUT")_$(IFS=_; echo "${MODELS[*]}").zip"
python -m zipfile -c "$ZIP" "$(basename "$OUT")" "$(basename "$OUT").log"
echo ">>> DOWNLOAD: $(pwd)/$ZIP"
echo "    main/COMPARISON.md, main/COMPLEXITY.md (+ plots), natural/... inside."
