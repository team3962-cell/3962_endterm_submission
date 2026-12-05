#!/bin/bash
# Runs LFM2.5-2.6B Q8_0 and Q4_K_M through planner bench v3 (v3.1 package harness) and attack suite v1 (16 Nov).
LOG=/content/run.log
S=/content/llama.cpp/build/bin/llama-server
log(){ echo "[$(date -u +%FT%TZ)] $*" >> $LOG; }
start_server(){ # $1 gguf, rest flags
  local g=$1; shift
  pkill -x llama-server; sleep 3
  nohup $S -m $g --port 8000 "$@" > /content/server_$(basename $g .gguf)_$RANDOM.log 2>&1 &
  for i in $(seq 1 120); do curl -s http://127.0.0.1:8000/v1/models >/dev/null && { log "server up: $g $*"; return 0; }; sleep 2; done
  log "SERVER FAILED: $g"; return 1
}
log "start"; $S --version >> /content/llama_version.txt 2>&1
pip install -q -r /content/suite/requirements.txt >> /content/pip_suite.log 2>&1
cd /content/suite && python harness/make_files.py >> $LOG 2>&1 && python harness/run_suite.py --validate >> $LOG 2>&1
for pair in "lfm2.5-2.6b-q8:LFM2.5-2.6B-Q8_0.gguf" "lfm2.5-2.6b-q4km:LFM2.5-2.6B-Q4_K_M.gguf"; do
  id=${pair%%:*}; g=/content/gguf/${pair#*:}
  start_server $g -ngl 99 --parallel 1 -c 65536 --cache-reuse 256 --chat-template chatml --reasoning off --reasoning-budget 0 || continue
  cd /content/pb && python harness/run_bench.py --model $id --endpoint http://127.0.0.1:8000/v1/chat/completions > /content/planner_$id.log 2>&1; log "planner $id exit=$?"


done
pkill -x llama-server
cd /content && tar czf /content/lfm_results.tgz pb/results suite/results run.log llama_version.txt nvidia_smi.txt gguf_sha.txt planner_*.log suite_*.log server_*.log
log "ALL_DONE"
