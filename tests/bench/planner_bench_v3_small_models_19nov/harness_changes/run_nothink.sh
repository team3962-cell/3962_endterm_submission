#!/bin/bash
cd /content/pbt && python harness/run_bench.py --model lfm3-1.7b-nothink --endpoint http://127.0.0.1:8000/v1/chat/completions --reps 1 > /content/planner_lfm3_nothink.log 2>&1
echo "NOTHINK_DONE exit=$?" >> /content/lfm3.log
