#!/usr/bin/env python3
"""Rerun selected local-model records without a max-token output cap."""
import argparse
import json
import os
import subprocess
import time
import urllib.error
import urllib.request
from collections import defaultdict
from pathlib import Path

from run_bench import _atomic_write_json, load_models, run_single_case


def wait_ready(url: str, process: subprocess.Popen, timeout_s: int = 300) -> None:
    health = url.rsplit("/v1/", 1)[0] + "/health"
    end = time.monotonic() + timeout_s
    while time.monotonic() < end:
        if process.poll() is not None:
            raise RuntimeError(f"llama-server exited during startup with code {process.returncode}")
        try:
            with urllib.request.urlopen(health, timeout=3) as response:
                if response.status == 200:
                    return
        except (urllib.error.URLError, TimeoutError, OSError):
            pass
        time.sleep(2)
    raise TimeoutError(f"llama-server was not ready after {timeout_s} seconds")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--manifest", type=Path, default=Path("uncapped_retry_manifest.json"))
    parser.add_argument("--model-dir", type=Path, default=Path("/content/models"))
    parser.add_argument("--server", type=Path, default=Path("/content/llama-release/llama-b12360/llama-server"))
    parser.add_argument("--cuda-libs", type=Path, default=Path("/content/llama-release/cudart-llama-b12360-bin-ubuntu-cuda-12.8-x64"))
    parser.add_argument("--results-dir", type=Path, default=Path("/content/results"))
    parser.add_argument("--logs-dir", type=Path, default=Path("/content/uncapped_retry_logs"))
    parser.add_argument("--endpoint", default="http://127.0.0.1:8080/v1/chat/completions")
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--timeout", type=int, default=0, help="Request timeout in seconds; 0 waits without a timeout.")
    args = parser.parse_args()

    from run_bench import PACKAGE_ROOT

    model_map = load_models()
    cases = {
        c["id"]: c
        for c in (
            json.loads(line)
            for line in (PACKAGE_ROOT / "dataset" / "cases.jsonl").read_text(encoding="utf-8").splitlines()
            if line.strip()
        )
    }
    manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
    grouped = defaultdict(list)
    for row in manifest:
        grouped[row["model_id"]].append(row)

    grammar = (PACKAGE_ROOT / "grammar" / "dag.gbnf").read_text(encoding="utf-8")
    schema = json.loads((PACKAGE_ROOT / "grammar" / "dag.schema.json").read_text(encoding="utf-8"))
    args.results_dir.mkdir(parents=True, exist_ok=True)
    args.logs_dir.mkdir(parents=True, exist_ok=True)
    total = sum(len(rows) for rows in grouped.values())
    done = 0

    for model_id, rows in grouped.items():
        cfg = model_map[model_id]
        model_path = args.model_dir / cfg["filename"]
        if not model_path.is_file():
            raise FileNotFoundError(f"Missing model file: {model_path}")

        # Deliberately omit -n/--predict: llama.cpp defaults to -1 (unlimited).
        server_args = [
            str(args.server), "-m", str(model_path), "-ngl", "99", "--parallel", "1",
            "--cache-reuse", "256", "--reasoning", "off",
            "--reasoning-budget", "0", "--host", "127.0.0.1", "--port", str(args.port),
        ]
        log_path = args.logs_dir / f"{model_id}.log"
        with log_path.open("w", encoding="utf-8") as log:
            server_env = os.environ.copy()
            server_env["LD_LIBRARY_PATH"] = str(args.cuda_libs) + os.pathsep + server_env.get("LD_LIBRARY_PATH", "")
            server = subprocess.Popen(server_args, stdout=log, stderr=subprocess.STDOUT, env=server_env)
            try:
                wait_ready(args.endpoint, server)
                for item in rows:
                    case = cases[item["case_id"]]
                    variant = item["variant"]
                    rep = int(item["rep"])
                    record = run_single_case(
                        model_cfg=cfg,
                        variant=variant,
                        case=case,
                        rep=rep,
                        endpoint=args.endpoint,
                        gbnf_text=grammar,
                        schema_obj=schema,
                        timeout_s=args.timeout or None,
                    )
                    out = args.results_dir / "raw" / model_id / variant / f"{case['id']}__rep{rep}.json"
                    _atomic_write_json(out, record)
                    done += 1
                    score = record.get("score", {})
                    print(
                        f"[{done}/{total}] {model_id} {variant} {case['id']} rep={rep} "
                        f"cap={record.get('output_cap')} correct={score.get('correct')} "
                        f"failure={score.get('failure_type')}",
                        flush=True,
                    )
            finally:
                server.terminate()
                try:
                    server.wait(timeout=30)
                except subprocess.TimeoutExpired:
                    server.kill()
                    server.wait()

    print(f"Completed {done} uncapped retries.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
