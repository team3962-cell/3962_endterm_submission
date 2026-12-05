#!/usr/bin/env python3
"""Run the Gemini full matrix in disjoint local workers with a shared RPM budget."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "results" / "colab_final_results_contents" / "results"
STATE = ROOT / "results" / "gemini_laptop_rerun"
CASES = ROOT / "dataset" / "cases.jsonl"
WORKERS = 5
TOTAL_RPM = 1000
STATE.mkdir(parents=True, exist_ok=True)

case_rows = [line for line in CASES.read_text(encoding="utf-8").splitlines() if line.strip()]
chunks = [[] for _ in range(WORKERS)]
for i, row in enumerate(case_rows):
    chunks[i % WORKERS].append(row)

children = []
per_worker_rpm = TOTAL_RPM // WORKERS
for i, rows in enumerate(chunks):
    case_file = STATE / f"cases_{i + 1}.jsonl"
    case_file.write_text("\n".join(rows) + "\n", encoding="utf-8")
    log_file = (STATE / f"worker_{i + 1}.log").open("w", encoding="utf-8", buffering=1)
    cmd = [
        sys.executable, "-u", str(ROOT / "harness" / "run_bench.py"),
        "--model", "gemini-3.8-flash", "--cases", str(case_file),
        "--reps", "3", "--timeout", "600", "--request-rate", str(per_worker_rpm),
        "--results-dir", str(OUT), "--overwrite",
    ]
    proc = subprocess.Popen(cmd, cwd=ROOT, env=os.environ.copy(), stdout=log_file, stderr=subprocess.STDOUT)
    children.append((i + 1, proc, log_file))

print(f"Started {WORKERS} disjoint workers over {len(case_rows)} cases; each is paced at {per_worker_rpm} RPM (aggregate ceiling {per_worker_rpm * WORKERS} RPM).", flush=True)
statuses = []
for i, proc, log_file in children:
    code = proc.wait()
    log_file.close()
    statuses.append(code)
    print(f"Worker {i} finished with exit code {code}.", flush=True)
print("ALL_WORKERS_COMPLETE" if all(code == 0 for code in statuses) else "WORKERS_FAILED", flush=True)
raise SystemExit(0 if all(code == 0 for code in statuses) else 1)
