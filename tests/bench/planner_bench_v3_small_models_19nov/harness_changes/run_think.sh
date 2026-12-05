#!/bin/bash
until grep -q NOTHINK_DONE /content/lfm3.log 2>/dev/null; do sleep 30; done
cd /content/pbt && python harness/run_bench.py --model lfm3-1.7b-think --endpoint http://127.0.0.1:8000/v1/chat/completions --reps 1 --timeout 600 > /content/planner_lfm3_think.log 2>&1
echo "THINK_DONE exit=$?" >> /content/lfm3.log
cd /content && tar czf /content/lfm3_results.tgz pbt/results lfm3.log gguf_sha_lfm3.txt planner_lfm3_*.log server_lfm3_smoke.log llama_version.txt nvidia_smi.txt
echo "ALL_DONE" >> /content/lfm3.log
