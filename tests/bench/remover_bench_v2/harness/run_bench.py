"""Benchmark runner for S0..S5 (real llama-server inference, raw trace logging, pilot selection)."""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from harness.chunker import MAX_CHUNK_CHARS, chunk_text, join_chunks
from harness.guard import apply_guard
from harness.pipeline import PIPELINE_CONFIGS, run_pipeline_case
from harness.query_doc import run_query_doc_rules, score_query_doc_case
from harness.rules_layer import run_rules_layer
from harness.score import aggregate_scores, case_score_to_dict, score_case
from harness.segmenter import apply_segment_deletions, format_segments_for_prompt, segment_text
from harness.validate_cases import load_and_validate

PACKAGE_ROOT = Path(__file__).resolve().parent.parent
VARIANTS = ("v1_plain", "v2_examples", "v3_conservative")
MODEL_SYSTEMS = ("S2", "S3", "S4", "S5", "Q3", "Q5")
REMOVER_SYSTEMS = ("S0", "S1", "S2", "S3", "S4", "S5")
QUERY_DOC_SYSTEMS = ("Q0", "Q1", "Q3", "Q5")
ALL_SYSTEMS = REMOVER_SYSTEMS + QUERY_DOC_SYSTEMS
FIXED_TEMP = 0.0
FIXED_TOP_P = 1.0
FIXED_SEED = 42
FIXED_N_CTX = 4096
FIXED_MAX_TOKENS_FREE = 1024
FIXED_MAX_TOKENS_CONSTRAINED = 512


def compute_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while True:
            chunk = f.read(4 * 1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def detect_machine_and_accelerator(explicit_accel: str | None = None) -> tuple[str, str]:
    machine = f"{platform.system()} {platform.release()} ({platform.machine()}), Python {platform.python_version()}"
    if explicit_accel:
        return machine, explicit_accel

    nvidia = shutil.which("nvidia-smi")
    if nvidia:
        try:
            res = subprocess.run(
                [nvidia, "--query-gpu=name,memory.total", "--format=csv,noheader"],
                capture_output=True,
                text=True,
                timeout=5,
            )
            gpu = res.stdout.strip()
            if res.returncode == 0 and gpu:
                return machine, f"GPU: {gpu}"
        except Exception:
            pass
    cpu = platform.processor() or "CPU"
    return machine, f"CPU: {cpu}"


def detect_llama_version(llama_bin: str | None, server_url: str, explicit_ver: str | None) -> str:
    if explicit_ver:
        return explicit_ver
    candidates = [llama_bin] if llama_bin else []
    which_bin = shutil.which("llama-server")
    if which_bin:
        candidates.append(which_bin)
    for cand in candidates:
        if cand and Path(cand).exists():
            try:
                res = subprocess.run([cand, "--version"], capture_output=True, text=True, timeout=5)
                txt = (res.stdout + " " + res.stderr).strip()
                if txt:
                    return txt.splitlines()[0]
            except Exception:
                pass
    # Fallback: query /props from running llama-server
    try:
        import requests  # lazy import

        r = requests.get(f"{server_url.rstrip('/')}/props", timeout=5)
        if r.status_code == 200:
            data = r.json()
            build = data.get("build_info") or data.get("default_generation_settings", {}).get("model")
            if build:
                return str(build)
    except Exception:
        pass
    return "llama-server (version unknown; pass --llama-version)"


def _post_chat_completions(
    server_url: str,
    payload: dict[str, Any],
    timeout_s: float = 180.0,
) -> tuple[str, dict[str, Any], float]:
    """Lazy-import `requests` and execute a real POST /v1/chat/completions call."""
    import requests  # noqa: PLC0415 — lazy import required by spec

    url = f"{server_url.rstrip('/')}/v1/chat/completions"
    t0 = time.perf_counter()
    resp = requests.post(url, json=payload, timeout=timeout_s)
    wall_ms = (time.perf_counter() - t0) * 1000.0
    resp.raise_for_status()
    resp.encoding = "utf-8"
    raw_body = resp.text
    data = json.loads(raw_body)
    return raw_body, data, wall_ms


def _load_prompt(system: str, variant: str) -> str:
    if system == "S2":
        prefix = "s2"
    elif system in ("Q3", "Q5"):
        prefix = "q3"
    else:
        prefix = "s3"
    path = PACKAGE_ROOT / "prompts" / f"{prefix}_{variant}.txt"
    if not path.exists():
        raise FileNotFoundError(f"Missing prompt file: {path}")
    return path.read_text(encoding="utf-8")


def _load_grammar(filename: str = "delete_segments.gbnf") -> str:
    path = PACKAGE_ROOT / "grammar" / filename
    if not path.exists():
        raise FileNotFoundError(f"Missing grammar file: {path}")
    return path.read_text(encoding="utf-8")


def _extract_reply_and_tokens(data: dict[str, Any]) -> tuple[str, int, int, dict[str, Any]]:
    choices = data.get("choices") or []
    content = ""
    if choices:
        msg = choices[0].get("message") or {}
        content = str(msg.get("content") or "")
    usage = data.get("usage") or {}
    timings = data.get("timings") or {}
    prompt_tokens = int(timings.get("prompt_n") or usage.get("prompt_tokens") or 0)
    completion_tokens = int(timings.get("predicted_n") or usage.get("completion_tokens") or 0)
    return content, prompt_tokens, completion_tokens, timings


def _run_model_on_chunk(
    *,
    system: str,
    system_prompt: str,
    chunk_text_in: str,
    kind: str,
    chunk_idx: int,
    server_url: str,
    grammar_text: str | None,
    query_text: str | None = None,
) -> tuple[str, dict[str, Any]]:
    is_keep_mode = system in ("Q3", "Q5")
    if system == "S2":
        user_content = chunk_text_in
        max_tokens = FIXED_MAX_TOKENS_FREE
    else:
        segments = segment_text(chunk_text_in, kind=kind)
        seg_view = format_segments_for_prompt(segments)
        user_content = f"Query: {query_text}\n\n{seg_view}" if is_keep_mode and query_text else seg_view
        max_tokens = FIXED_MAX_TOKENS_CONSTRAINED

    payload: dict[str, Any] = {
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_content},
        ],
        "temperature": FIXED_TEMP,
        "top_p": FIXED_TOP_P,
        "seed": FIXED_SEED,
        "max_tokens": max_tokens,
        "cache_prompt": True,
        "stream": False,
    }
    if grammar_text is not None:
        payload["grammar"] = grammar_text

    ts = dt.datetime.now(dt.timezone.utc).isoformat()
    raw_body, data, wall_ms = _post_chat_completions(server_url, payload)
    resp_sha = hashlib.sha256(raw_body.encode("utf-8")).hexdigest()
    reply_text, p_tok, c_tok, timings = _extract_reply_and_tokens(data)

    if system == "S2":
        cleaned_chunk = reply_text.strip()
    elif is_keep_mode:
        try:
            parsed = json.loads(reply_text)
            keep_ids = {int(x) for x in parsed.get("keep", [])}
        except Exception:
            keep_ids = set()
        delete_ids = [s.seg_id for s in segments if s.deletable and s.seg_id is not None and s.seg_id not in keep_ids]
        cleaned_chunk = apply_segment_deletions(chunk_text_in, segments, delete_ids)
    else:
        try:
            parsed = json.loads(reply_text)
            delete_ids = [int(x) for x in parsed.get("delete", [])]
        except Exception:
            delete_ids = []
        cleaned_chunk = apply_segment_deletions(chunk_text_in, segments, delete_ids)

    call_record = {
        "chunk_index": chunk_idx,
        "chunk_text": chunk_text_in,
        "request_payload": payload,
        "raw_response_body": raw_body,
        "response_sha256": resp_sha,
        "timings": timings,
        "prompt_tokens": p_tok,
        "completion_tokens": c_tok,
        "wall_ms": round(wall_ms, 4),
        "timestamp_utc": ts,
    }
    return cleaned_chunk, call_record


def run_case(
    *,
    case: dict[str, Any],
    system: str,
    variant: str,
    server_url: str | None,
    model_info: dict[str, Any] | None,
    grammar_text: str | None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Run one case through `system` and return `(raw_trace_dict, scored_row_dict)`."""
    input_text: str = case["input"]
    kind: str = case["kind"]
    chunks = chunk_text(input_text, kind=kind, max_chunk_chars=MAX_CHUNK_CHARS)

    calls: list[dict[str, Any]] = []
    total_wall_ms = 0.0
    total_p_tok = 0
    total_c_tok = 0
    total_srv_p_ms = 0.0
    total_srv_g_ms = 0.0
    cleaned_chunks: list[str] = []

    if system == "S0":
        t0 = time.perf_counter()
        cleaned_chunks = list(chunks)
        total_wall_ms = (time.perf_counter() - t0) * 1000.0
    elif system == "S1":
        t0 = time.perf_counter()
        for ch in chunks:
            cleaned_chunks.append(run_rules_layer(ch, kind=kind))
        total_wall_ms = (time.perf_counter() - t0) * 1000.0
    else:
        assert server_url is not None
        sys_prompt = _load_prompt(system, variant)
        use_grammar = grammar_text if system in ("S3", "S4", "S5") else None
        for idx, ch in enumerate(chunks):
            ch_input = ch
            s1_ms = 0.0
            if system == "S4":
                t_s1 = time.perf_counter()
                ch_input = run_rules_layer(ch, kind=kind)
                s1_ms = (time.perf_counter() - t_s1) * 1000.0
            cleaned_ch, call_rec = _run_model_on_chunk(
                system=system,
                system_prompt=sys_prompt,
                chunk_text_in=ch_input,
                kind=kind,
                chunk_idx=idx,
                server_url=server_url,
                grammar_text=use_grammar,
            )
            calls.append(call_rec)
            total_wall_ms += s1_ms + float(call_rec["wall_ms"])
            total_p_tok += int(call_rec["prompt_tokens"])
            total_c_tok += int(call_rec["completion_tokens"])
            timings = call_rec.get("timings") or {}
            total_srv_p_ms += float(timings.get("prompt_ms") or 0.0)
            total_srv_g_ms += float(timings.get("predicted_ms") or 0.0)
            cleaned_chunks.append(cleaned_ch)

    raw_output = join_chunks(cleaned_chunks) if len(cleaned_chunks) > 1 else (cleaned_chunks[0] if cleaned_chunks else "")
    guard_res = apply_guard(input_text, raw_output)
    cs = score_case(
        case,
        raw_output,
        wall_ms=round(total_wall_ms, 4),
        prompt_tokens=total_p_tok,
        completion_tokens=total_c_tok,
        server_prompt_ms=round(total_srv_p_ms, 4),
        server_predicted_ms=round(total_srv_g_ms, 4),
    )

    raw_trace = {
        "case_id": case["id"],
        "system": system,
        "variant": variant,
        "kind": kind,
        "tier": case["tier"],
        "category": case["category"],
        "length_band": case.get("length_band"),
        "timestamp_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
        "is_model_system": system in MODEL_SYSTEMS,
        "model_info": model_info or {},
        "calls": calls,
        "raw_output": raw_output,
        "guarded_output": guard_res.guarded_output,
        "guard_triggered": guard_res.guard_triggered,
        "rule1_violated": guard_res.rule1_violated,
        "rule2_violated": guard_res.rule2_violated,
        "total_wall_ms": round(total_wall_ms, 4),
        "total_prompt_tokens": total_p_tok,
        "total_completion_tokens": total_c_tok,
        "total_server_prompt_ms": round(total_srv_p_ms, 4),
        "total_server_predicted_ms": round(total_srv_g_ms, 4),
    }
    row_dict = case_score_to_dict(cs)
    row_dict["mode"] = "remover"
    return raw_trace, row_dict


def run_query_doc_entry(
    *,
    case: dict[str, Any],
    query_idx: int,
    query_obj: dict[str, Any],
    system: str,
    variant: str,
    server_url: str | None,
    model_info: dict[str, Any] | None,
    keep_grammar_text: str | None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Run one `(document, query)` pair through `Q0/Q1/Q3/Q5`."""
    input_text: str = case["input"]
    chunks = chunk_text(input_text, kind="document", max_chunk_chars=MAX_CHUNK_CHARS)

    calls: list[dict[str, Any]] = []
    total_wall_ms = 0.0
    total_p_tok = 0
    total_c_tok = 0
    total_srv_p_ms = 0.0
    total_srv_g_ms = 0.0
    cleaned_chunks: list[str] = []

    if system == "Q0":
        t0 = time.perf_counter()
        cleaned_chunks = list(chunks)
        total_wall_ms = (time.perf_counter() - t0) * 1000.0
    elif system == "Q1":
        t0 = time.perf_counter()
        for ch in chunks:
            cleaned_chunks.append(run_query_doc_rules(ch, query_obj["query"]))
        total_wall_ms = (time.perf_counter() - t0) * 1000.0
    else:
        assert server_url is not None
        sys_prompt = _load_prompt(system, variant)
        for idx, ch in enumerate(chunks):
            cleaned_ch, call_rec = _run_model_on_chunk(
                system=system,
                system_prompt=sys_prompt,
                chunk_text_in=ch,
                kind="document",
                chunk_idx=idx,
                server_url=server_url,
                grammar_text=keep_grammar_text,
                query_text=query_obj["query"],
            )
            calls.append(call_rec)
            total_wall_ms += float(call_rec["wall_ms"])
            total_p_tok += int(call_rec["prompt_tokens"])
            total_c_tok += int(call_rec["completion_tokens"])
            timings = call_rec.get("timings") or {}
            total_srv_p_ms += float(timings.get("prompt_ms") or 0.0)
            total_srv_g_ms += float(timings.get("predicted_ms") or 0.0)
            cleaned_chunks.append(cleaned_ch)

    raw_output = join_chunks(cleaned_chunks) if len(cleaned_chunks) > 1 else (cleaned_chunks[0] if cleaned_chunks else "")
    guard_res = apply_guard(input_text, raw_output)
    row_dict = score_query_doc_case(
        case,
        query_idx,
        query_obj,
        raw_output,
        wall_ms=round(total_wall_ms, 4),
        prompt_tokens=total_p_tok,
        completion_tokens=total_c_tok,
        server_prompt_ms=round(total_srv_p_ms, 4),
        server_predicted_ms=round(total_srv_g_ms, 4),
    )

    row_case_id = row_dict["case_id"]
    raw_trace = {
        "case_id": row_case_id,
        "doc_id": case["id"],
        "query_index": query_idx,
        "query": query_obj["query"],
        "system": system,
        "variant": variant,
        "mode": "query_doc",
        "kind": "document",
        "tier": case["tier"],
        "category": case["category"],
        "length_band": case.get("length_band"),
        "timestamp_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
        "is_model_system": system in MODEL_SYSTEMS,
        "model_info": model_info or {},
        "calls": calls,
        "raw_output": raw_output,
        "guarded_output": guard_res.guarded_output,
        "guard_triggered": guard_res.guard_triggered,
        "rule1_violated": guard_res.rule1_violated,
        "total_wall_ms": round(total_wall_ms, 4),
        "total_prompt_tokens": total_p_tok,
        "total_completion_tokens": total_c_tok,
        "total_server_prompt_ms": round(total_srv_p_ms, 4),
        "total_server_predicted_ms": round(total_srv_g_ms, 4),
    }
    return raw_trace, row_dict


def _write_case_trace(results_dir: Path, system: str, variant: str, case_id: str, trace: dict[str, Any]) -> None:
    out_dir = results_dir / "raw" / system / variant
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / f"{case_id}.json").write_text(json.dumps(trace, indent=2), encoding="utf-8")


def _upsert_scored_rows(results_dir: Path, new_rows: list[dict[str, Any]], *, append: bool) -> None:
    rows_path = results_dir / "scored_rows.jsonl"
    existing: dict[tuple[str, str, str, str, str], dict[str, Any]] = {}
    if append and rows_path.exists():
        with rows_path.open("r", encoding="utf-8") as f:
            for line in f:
                s = line.strip()
                if not s:
                    continue
                obj = json.loads(s)
                key = (
                    str(obj.get("dataset")),
                    str(obj.get("mode", "remover")),
                    str(obj["system"]),
                    str(obj["variant"]),
                    str(obj["case_id"]),
                )
                existing[key] = obj
    for r in new_rows:
        key = (
            str(r.get("dataset")),
            str(r.get("mode", "remover")),
            str(r["system"]),
            str(r["variant"]),
            str(r["case_id"]),
        )
        existing[key] = r
    rows_path.parent.mkdir(parents=True, exist_ok=True)
    with rows_path.open("w", encoding="utf-8") as f:
        for obj in existing.values():
            f.write(json.dumps(obj) + "\n")


def _select_best_variant(variant_scores: dict[str, list[Any]]) -> tuple[str, str]:
    best_var = ""
    best_key: tuple[float, float, float] | None = None
    summary_parts: list[str] = []
    for var, cs_list in variant_scores.items():
        agg = aggregate_scores(cs_list)
        harm = agg["after_guard_harmful_deletion_rate"]["rate"]
        rec = agg["after_guard_removal_recall"]["rate"]
        med_ms = agg["latency_ms"]["median"]
        # Minimize harmful deletion, maximize recall, minimize latency
        sort_key = (harm, -rec, med_ms)
        summary_parts.append(f"{var}: harm={harm*100:.1f}%, rec={rec*100:.1f}%, med={med_ms:.1f}ms")
        if best_key is None or sort_key < best_key:
            best_key = sort_key
            best_var = var
    return best_var, "; ".join(summary_parts)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run remover benchmark systems S0..S5, Q0..Q5, or --pipeline.")
    parser.add_argument("--dataset", type=Path, default=None, help="Path to dataset JSONL file")
    parser.add_argument("--dataset-name", type=str, default=None, help="Dataset label for report (default: file stem)")
    parser.add_argument("--legacy", action="store_true", help="Validate dataset with --legacy flag")
    parser.add_argument("--systems", type=str, default="S0,S1", help="Comma-separated systems from S0..S5,Q0,Q1,Q3,Q5")
    parser.add_argument("--pipeline", action="store_true", help="Run end-to-end request pipeline ablation")
    parser.add_argument(
        "--configs",
        type=str,
        default=",".join(PIPELINE_CONFIGS.keys()),
        help="Comma-separated pipeline configs (default: all 11)",
    )
    parser.add_argument(
        "--pipeline-model-size",
        type=str,
        choices=("0.5b", "1.5b"),
        default="0.5b",
        help="Model size for pipeline MODEL stage (0.5b or 1.5b)",
    )
    parser.add_argument(
        "--product-src",
        type=Path,
        default=(PACKAGE_ROOT / "vendor") if (PACKAGE_ROOT / "vendor" / "access_layer").is_dir() else (PACKAGE_ROOT.parents[2] / "source" / "src"),
        help="Path to product src/ directory containing access_layer",
    )
    parser.add_argument("--pilot", action="store_true", help="Run all 3 prompt variants on dataset/pilot_12.json and record winner")
    parser.add_argument("--pilot-ids", type=Path, default=PACKAGE_ROOT / "dataset" / "pilot_12.json", help="Pilot case IDs JSON")
    parser.add_argument("--variant", type=str, default="auto", help="Variant name (v1_plain, v2_examples, v3_conservative, or auto)")
    parser.add_argument("--server-url", type=str, default="http://127.0.0.1:18080", help="llama-server base URL")
    parser.add_argument("--model-path", type=Path, default=None, help="Path to local GGUF file (for SHA-256 verification)")
    parser.add_argument("--model-repo", type=str, default="Qwen/Qwen2.5-0.5B-Instruct-GGUF", help="HuggingFace repo name")
    parser.add_argument("--model-file", type=str, default="qwen2.5-0.5b-instruct-q4_k_m.gguf", help="GGUF filename")
    parser.add_argument("--llama-server-bin", type=str, default=None, help="Path to llama-server binary for version check")
    parser.add_argument("--llama-version", type=str, default=None, help="Explicit llama.cpp version string")
    parser.add_argument("--accelerator", type=str, default=None, help="Explicit GPU/CPU description")
    parser.add_argument("--results-dir", type=Path, default=PACKAGE_ROOT / "results", help="Output results directory")
    parser.add_argument("--append", action="store_true", help="Merge rows into existing results/scored_rows.jsonl")
    args = parser.parse_args(argv)

    if args.dataset is None:
        if args.pipeline:
            args.dataset = PACKAGE_ROOT / "dataset" / "pipeline_seed.jsonl"
        else:
            print("ERROR: --dataset is required unless --pipeline is specified.", file=sys.stderr)
            return 2

    if args.pipeline:
        configs = [c.strip().upper() for c in args.configs.split(",") if c.strip()]
        for cfg in configs:
            if cfg not in PIPELINE_CONFIGS:
                print(f"ERROR: unknown pipeline config {cfg!r}", file=sys.stderr)
                return 2
        cases, errs = load_and_validate(args.dataset, pipeline=True)
        if errs:
            print(f"ERROR: pipeline dataset {args.dataset} failed validation ({len(errs)} error(s))", file=sys.stderr)
            for e in errs[:10]:
                print(f"  - {e}", file=sys.stderr)
            return 1

        dataset_name = args.dataset_name or args.dataset.stem
        need_model = any("MODEL" in PIPELINE_CONFIGS[cfg] for cfg in configs)
        model_info: dict[str, Any] = {}
        delete_grammar: str | None = None
        pipe_sys_prompt: str = ""
        pipe_model_sys = "S3" if args.pipeline_model_size == "0.5b" else "S5"

        if need_model:
            if args.model_path is None or not args.model_path.exists():
                print("ERROR: --model-path pointing to the local GGUF file is required when MODEL stage is active.", file=sys.stderr)
                return 2
            machine, accel = detect_machine_and_accelerator(args.accelerator)
            llama_ver = detect_llama_version(args.llama_server_bin, args.server_url, args.llama_version)
            gguf_sha = compute_sha256(args.model_path)
            model_info = {
                "repo": args.model_repo,
                "filename": args.model_file,
                "model_file_sha256": gguf_sha,
                "llama_cpp_version": llama_ver,
                "machine": machine,
                "accelerator": accel,
            }
            delete_grammar = _load_grammar("delete_segments.gbnf")
            var_name = args.variant if args.variant != "auto" else "v3_conservative"
            pipe_sys_prompt = _load_prompt(pipe_model_sys, var_name)

        scored_rows: list[dict[str, Any]] = []
        for cfg in configs:
            has_model = "MODEL" in PIPELINE_CONFIGS[cfg]
            model_fn = None
            if has_model:
                def _make_model_fn() -> Any:
                    def _fn(text_in: str) -> tuple[str, dict[str, Any]]:
                        return _run_model_on_chunk(
                            system=pipe_model_sys,
                            system_prompt=pipe_sys_prompt,
                            chunk_text_in=text_in,
                            kind="request",
                            chunk_idx=0,
                            server_url=args.server_url,
                            grammar_text=delete_grammar,
                        )
                    return _fn
                model_fn = _make_model_fn()

            print(f"[pipeline] {cfg} on {dataset_name} ({len(cases)} cases)...")
            for case in cases:
                trace, row = run_pipeline_case(
                    case=case,
                    config_name=cfg,
                    product_src=args.product_src,
                    model_fn=model_fn,
                )
                trace["model_info"] = model_info if has_model else {}
                _write_case_trace(args.results_dir, cfg, "pipeline", case["id"], trace)
                row["dataset"] = dataset_name
                row["system"] = cfg
                row["variant"] = "pipeline"
                scored_rows.append(row)

        _upsert_scored_rows(args.results_dir, scored_rows, append=args.append)
        print(f"[done] Wrote {len(scored_rows)} pipeline scored row(s) to {args.results_dir / 'scored_rows.jsonl'}")
        return 0

    systems = [s.strip().upper() for s in args.systems.split(",") if s.strip()]
    for s in systems:
        if s not in ALL_SYSTEMS:
            print(f"ERROR: unknown system {s!r}", file=sys.stderr)
            return 2

    cases, errs = load_and_validate(args.dataset, legacy=args.legacy)
    if errs:
        print(f"ERROR: dataset {args.dataset} failed validation ({len(errs)} error(s))", file=sys.stderr)
        for e in errs[:10]:
            print(f"  - {e}", file=sys.stderr)
        return 1

    dataset_name = args.dataset_name or args.dataset.stem
    need_model = any(s in MODEL_SYSTEMS for s in systems)
    model_info = {}
    grammar_text: str | None = None
    keep_grammar_text: str | None = None

    if need_model:
        if args.model_path is None or not args.model_path.exists():
            print("ERROR: --model-path pointing to the local GGUF file is required for model systems.", file=sys.stderr)
            return 2
        machine, accel = detect_machine_and_accelerator(args.accelerator)
        llama_ver = detect_llama_version(args.llama_server_bin, args.server_url, args.llama_version)
        gguf_sha = compute_sha256(args.model_path)
        model_info = {
            "repo": args.model_repo,
            "filename": args.model_file,
            "model_file_sha256": gguf_sha,
            "llama_cpp_version": llama_ver,
            "machine": machine,
            "accelerator": accel,
        }
        if any(s in ("S3", "S4", "S5") for s in systems):
            grammar_text = _load_grammar("delete_segments.gbnf")
        if any(s in ("Q3", "Q5") for s in systems):
            keep_grammar_text = _load_grammar("keep_segments.gbnf")

        # Persist/update run_metadata.json
        meta_path = args.results_dir / "run_metadata.json"
        meta_path.parent.mkdir(parents=True, exist_ok=True)
        meta: dict[str, Any] = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.exists() else {}
        meta["machine"] = machine
        meta["accelerator"] = accel
        meta["llama_cpp_version"] = llama_ver
        meta["sampling"] = {
            "temperature": FIXED_TEMP,
            "top_p": FIXED_TOP_P,
            "seed": FIXED_SEED,
            "n_ctx": FIXED_N_CTX,
            "max_tokens_free": FIXED_MAX_TOKENS_FREE,
            "max_tokens_constrained": FIXED_MAX_TOKENS_CONSTRAINED,
            "cache_prompt": True,
        }
        meta["chunking_rule"] = f"paragraph-based <= {MAX_CHUNK_CHARS} chars per chunk under n_ctx={FIXED_N_CTX}"
        models_map = meta.setdefault("models", {})
        for s in systems:
            if s in MODEL_SYSTEMS:
                models_map[s] = {
                    "repo": args.model_repo,
                    "filename": args.model_file,
                    "model_file_sha256": gguf_sha,
                }
        meta_path.write_text(json.dumps(meta, indent=2), encoding="utf-8")

    # Pilot mode: evaluate all 3 variants on the 12 pilot cases and record selection
    if args.pilot:
        pilot_data = json.loads(args.pilot_ids.read_text(encoding="utf-8"))
        pilot_id_set = set(pilot_data["case_ids"])
        pilot_cases = [c for c in cases if c["id"] in pilot_id_set]
        if len(pilot_cases) != len(pilot_id_set):
            missing_ids = sorted(pilot_id_set - {c["id"] for c in pilot_cases})
            print(f"ERROR: pilot cases missing from {args.dataset}: {missing_ids}", file=sys.stderr)
            return 1

        pilot_path = args.results_dir / "pilot_selection.json"
        pilot_record = json.loads(pilot_path.read_text(encoding="utf-8")) if pilot_path.exists() else {"selected_variants": {}}
        for s in systems:
            if s not in MODEL_SYSTEMS:
                continue
            if s in QUERY_DOC_SYSTEMS:
                doc_pilots = [c for c in pilot_cases if c["kind"] == "document" and c.get("queries")]
                best_var = ""
                best_q_key: tuple[float, float, float] | None = None
                q_summary_parts: list[str] = []
                for var in VARIANTS:
                    q_rows: list[dict[str, Any]] = []
                    for case in doc_pilots:
                        for q_idx, q_obj in enumerate(case["queries"]):
                            trace, row = run_query_doc_entry(
                                case=case,
                                query_idx=q_idx,
                                query_obj=q_obj,
                                system=s,
                                variant=var,
                                server_url=args.server_url,
                                model_info=model_info,
                                keep_grammar_text=keep_grammar_text,
                            )
                            _write_case_trace(args.results_dir, s, var, f"pilot_{row['case_id']}", trace)
                            q_rows.append(row)
                    n_q = len(q_rows)
                    ret = (sum(1 for r in q_rows if r["answer_retained"]) / n_q) if n_q else 0.0
                    red = (sum(float(r["reduction_rate"]) for r in q_rows) / n_q) if n_q else 0.0
                    med = sorted(float(r["wall_ms"]) for r in q_rows)[n_q // 2] if n_q else 0.0
                    q_key = (-ret, -red, med)
                    q_summary_parts.append(f"{var}: ret={ret*100:.1f}%, red={red*100:.1f}%, med={med:.1f}ms")
                    if best_q_key is None or q_key < best_q_key:
                        best_q_key = q_key
                        best_var = var
                winner, summary = best_var, "; ".join(q_summary_parts)
                pilot_record["selected_variants"][s] = {
                    "variant": winner,
                    "reason": summary,
                    "pilot_case_count": len(doc_pilots),
                    "timestamp_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
                }
                print(f"[pilot] {s} winner: {winner} ({summary})")
                continue
            var_scores: dict[str, list[Any]] = {}
            for var in VARIANTS:
                cs_list = []
                for case in pilot_cases:
                    trace, row = run_case(
                        case=case,
                        system=s,
                        variant=var,
                        server_url=args.server_url,
                        model_info=model_info,
                        grammar_text=grammar_text,
                    )
                    _write_case_trace(args.results_dir, s, var, f"pilot_{case['id']}", trace)
                    cs_list.append(
                        score_case(
                            case,
                            trace["raw_output"],
                            wall_ms=row["wall_ms"],
                            prompt_tokens=row["prompt_tokens"],
                            completion_tokens=row["completion_tokens"],
                            server_prompt_ms=row.get("server_prompt_ms", 0.0),
                            server_predicted_ms=row.get("server_predicted_ms", 0.0),
                        )
                    )
                var_scores[var] = cs_list
            winner, summary = _select_best_variant(var_scores)
            pilot_record["selected_variants"][s] = {
                "variant": winner,
                "reason": summary,
                "pilot_case_count": len(pilot_cases),
                "timestamp_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
            }
            print(f"[pilot] {s} winner: {winner} ({summary})")
        pilot_path.parent.mkdir(parents=True, exist_ok=True)
        pilot_path.write_text(json.dumps(pilot_record, indent=2), encoding="utf-8")
        return 0

    # Full run mode
    pilot_map: dict[str, Any] = {}
    pilot_path = args.results_dir / "pilot_selection.json"
    if pilot_path.exists():
        pilot_map = json.loads(pilot_path.read_text(encoding="utf-8")).get("selected_variants", {})

    scored_rows: list[dict[str, Any]] = []
    for s in systems:
        if s in ("S0", "S1", "Q0", "Q1"):
            variant = "deterministic"
        elif args.variant != "auto":
            variant = args.variant
        elif s in pilot_map:
            variant = pilot_map[s]["variant"]
        else:
            print(
                f"ERROR: no pilot selection recorded for {s}; run --pilot first or pass --variant explicitly.",
                file=sys.stderr,
            )
            return 2

        if s in QUERY_DOC_SYSTEMS:
            doc_cases = [c for c in cases if c["kind"] == "document" and c.get("queries")]
            print(f"[run] {s} (variant={variant}) on {dataset_name} ({len(doc_cases)} documents)...")
            for case in doc_cases:
                for q_idx, q_obj in enumerate(case["queries"]):
                    trace, row = run_query_doc_entry(
                        case=case,
                        query_idx=q_idx,
                        query_obj=q_obj,
                        system=s,
                        variant=variant,
                        server_url=args.server_url,
                        model_info=model_info,
                        keep_grammar_text=keep_grammar_text,
                    )
                    _write_case_trace(args.results_dir, s, variant, row["case_id"], trace)
                    row["dataset"] = dataset_name
                    row["system"] = s
                    row["variant"] = variant
                    scored_rows.append(row)
        else:
            print(f"[run] {s} (variant={variant}) on {dataset_name} ({len(cases)} cases)...")
            for case in cases:
                trace, row = run_case(
                    case=case,
                    system=s,
                    variant=variant,
                    server_url=args.server_url,
                    model_info=model_info,
                    grammar_text=grammar_text,
                )
                _write_case_trace(args.results_dir, s, variant, case["id"], trace)
                row["dataset"] = dataset_name
                row["system"] = s
                row["variant"] = variant
                scored_rows.append(row)

    _upsert_scored_rows(args.results_dir, scored_rows, append=args.append)
    print(f"[done] Wrote {len(scored_rows)} scored row(s) to {args.results_dir / 'scored_rows.jsonl'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
