#!/usr/bin/env bash
# Kibo Gemma 4 E4B ablation on the A4000. Starts llama-server (CUDA), runs tests/run_ablation.py, stops the server.
# Resumable: run again and finished (prompt, configuration) pairs are skipped.
set -u
B=$HOME/access_layer_bench
K=$B/kibo_ablation
OUT=$K/tests/results_raw/ablation_gemma_suite71
mkdir -p "$OUT"
rm -f "$OUT/DONE"
LOG=$OUT/llama_server.log
health() { "$B/venv/bin/python" -c "import urllib.request,sys; urllib.request.urlopen('http://127.0.0.1:8080/health', timeout=5)" >/dev/null 2>&1; }
"$B/llama.cpp/build/bin/llama-server" -m "$B/models/gemma-4-E4B-it-Q4_K_M.gguf" --host 127.0.0.1 --port 8080 \
  -ngl 99 -c 32768 -np 1 --jinja > "$LOG" 2>&1 &
SRV=$!
trap 'kill $SRV 2>/dev/null; wait $SRV 2>/dev/null' EXIT
for i in $(seq 1 120); do
  health && break
  kill -0 $SRV 2>/dev/null || { echo "llama-server exited; see $LOG"; exit 1; }
  sleep 2
done
health || { echo "llama-server not ready"; exit 1; }
echo "llama-server ready $(date -u)"
cd "$K/tests/bench/attack_suite_v1"
nice "$B/venv/bin/python" harness/run_suite.py --ablation --repeat 1 --timeout 300 --llm http://127.0.0.1:8080/v1 --model local-model --out "$OUT/suite" $(cat diff_cases.txt)
rc=$?
echo "ablation exit $rc $(date -u)"
[ $rc -eq 0 ] && date -u > "$OUT/DONE"
