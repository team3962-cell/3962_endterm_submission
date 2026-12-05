"""Verification gate refusing reports if raw traces, hashes, token counts, or latencies fail checks."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any

MODEL_SYSTEMS = {"S2", "S3", "S4", "S5", "Q3", "Q5"}
PIPELINE_MODEL_CONFIGS = {"ALL", "NO_SCREEN", "NO_MASK", "NO_RULES", "NO_GUARD", "MASK_MODEL", "MODEL_ONLY"}

# Minimum physically plausible latency (ms) for a single real llama-server HTTP inference call:
# HTTP loopback + JSON parse (~0.3-1.0 ms) + prompt prefill (>=50 tokens) + >=1 decode pass
# over ~350 MB (Qwen2.5-0.5B Q4_K_M) or ~1.0 GB (1.5B Q4_K_M) of weights takes >=2.0 ms even
# on fast desktop/datacenter GPUs, while in-memory simulations/stubs run in <0.5 ms.
MIN_MODEL_CALL_LATENCY_MS = 2.0

_FORBIDDEN_WORDS_RE = re.compile(r"\b(?:sim|simulated|estimated)\b", re.IGNORECASE)
_SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")


def verify_scored_rows(
    results_dir: Path,
    scored_rows_path: Path | None = None,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Verify every row in `scored_rows.jsonl` against `results/raw/<system>/<variant>/<case>.json`.

    Returns `(rows, errors)`. Non-empty `errors` means verification failed and reporting MUST abort.
    """
    errors: list[str] = []
    rows_path = scored_rows_path or (results_dir / "scored_rows.jsonl")
    if not rows_path.exists():
        return [], [f"missing scored rows file: {rows_path}"]

    rows: list[dict[str, Any]] = []
    with rows_path.open("r", encoding="utf-8") as f:
        for line_no, line in enumerate(f, start=1):
            stripped = line.strip()
            if not stripped:
                continue
            if _FORBIDDEN_WORDS_RE.search(stripped):
                errors.append(f"{rows_path.name}:{line_no}: forbidden word ('sim'/'simulated'/'estimated') in result row")
            try:
                row = json.loads(stripped)
            except json.JSONDecodeError as exc:
                errors.append(f"{rows_path.name}:{line_no}: invalid JSON ({exc})")
                continue
            rows.append(row)

    if not rows:
        errors.append(f"{rows_path} contains 0 scored rows")
        return rows, errors

    raw_root = results_dir / "raw"
    for idx, row in enumerate(rows, start=1):
        system = row.get("system")
        variant = row.get("variant")
        case_id = row.get("case_id")
        dataset = row.get("dataset", "unknown")
        if not system or not variant or not case_id:
            errors.append(f"row {idx}: missing system/variant/case_id")
            continue

        raw_file = raw_root / str(system) / str(variant) / f"{case_id}.json"
        if not raw_file.exists():
            errors.append(f"row {idx} ({dataset}/{system}/{variant}/{case_id}): missing raw file {raw_file}")
            continue

        raw_text = raw_file.read_text(encoding="utf-8")
        try:
            raw_obj = json.loads(raw_text)
        except json.JSONDecodeError as exc:
            errors.append(f"{raw_file}: invalid JSON ({exc})")
            continue

        if raw_obj.get("case_id") != case_id or raw_obj.get("system") != system or raw_obj.get("variant") != variant:
            errors.append(f"{raw_file}: identity mismatch with scored row ({system}/{variant}/{case_id})")

        # Check metadata/calls only for model systems (and pipeline configs with MODEL active)
        is_model_row = (system in MODEL_SYSTEMS) or (
            row.get("mode") == "pipeline" and system in PIPELINE_MODEL_CONFIGS and not row.get("refused")
        )
        if is_model_row:
            # Check no forbidden simulation markers in raw telemetry fields (excluding user input/model output text)
            meta_check_blob = json.dumps({
                "system": raw_obj.get("system"),
                "variant": raw_obj.get("variant"),
                "model_info": raw_obj.get("model_info"),
            })
            if _FORBIDDEN_WORDS_RE.search(meta_check_blob):
                errors.append(f"{raw_file}: forbidden word ('sim'/'simulated'/'estimated') in metadata")

            model_info = raw_obj.get("model_info") or {}
            if not _SHA256_RE.match(str(model_info.get("model_file_sha256", ""))):
                errors.append(f"{raw_file}: missing or invalid 64-hex model_file_sha256 in model_info")
            for req_meta in ("llama_cpp_version", "machine", "accelerator"):
                val = str(model_info.get(req_meta, "")).strip()
                if not val or "unknown" in val.lower():
                    errors.append(f"{raw_file}: missing or unknown {req_meta!r} in model_info")

            calls = raw_obj.get("calls")
            if not isinstance(calls, list) or not calls:
                errors.append(f"{raw_file}: model system must have non-empty 'calls' list")
                continue

            for c_idx, call in enumerate(calls):
                if not isinstance(call, dict):
                    errors.append(f"{raw_file}: call[{c_idx}] is not a dict")
                    continue
                if not call.get("timestamp_utc"):
                    errors.append(f"{raw_file}: call[{c_idx}] missing timestamp_utc")
                req_payload = call.get("request_payload")
                if not isinstance(req_payload, dict) or not req_payload.get("messages"):
                    errors.append(f"{raw_file}: call[{c_idx}] missing full request_payload.messages")

                raw_body = call.get("raw_response_body")
                recorded_hash = call.get("response_sha256")
                if not isinstance(raw_body, str) or not raw_body:
                    errors.append(f"{raw_file}: call[{c_idx}] missing raw_response_body")
                else:
                    actual_hash = hashlib.sha256(raw_body.encode("utf-8")).hexdigest()
                    if recorded_hash != actual_hash:
                        errors.append(
                            f"{raw_file}: call[{c_idx}] response_sha256 mismatch (expected {actual_hash}, got {recorded_hash})"
                        )

                timings = call.get("timings")
                if not isinstance(timings, dict) or not timings:
                    errors.append(f"{raw_file}: call[{c_idx}] missing server timings dict")
                else:
                    p_n = timings.get("prompt_n")
                    g_n = timings.get("predicted_n")
                    p_ms = timings.get("prompt_ms")
                    g_ms = timings.get("predicted_ms")
                    if not isinstance(p_n, int) or p_n <= 0:
                        errors.append(f"{raw_file}: call[{c_idx}] missing/invalid timings.prompt_n ({p_n!r})")
                    if not isinstance(g_n, int) or g_n < 1:
                        errors.append(f"{raw_file}: call[{c_idx}] missing/invalid timings.predicted_n ({g_n!r})")
                    if not isinstance(p_ms, (int, float)) or not isinstance(g_ms, (int, float)) or (p_ms + g_ms) <= 0:
                        errors.append(f"{raw_file}: call[{c_idx}] invalid server prompt_ms/predicted_ms")

                wall_ms = call.get("wall_ms")
                if not isinstance(wall_ms, (int, float)) or wall_ms < MIN_MODEL_CALL_LATENCY_MS:
                    errors.append(
                        f"{raw_file}: call[{c_idx}] wall_ms={wall_ms!r} below physical floor {MIN_MODEL_CALL_LATENCY_MS} ms"
                    )
                elif isinstance(timings, dict):
                    srv_total = float(timings.get("prompt_ms", 0) or 0) + float(timings.get("predicted_ms", 0) or 0)
                    if srv_total > 0 and wall_ms < 0.5 * srv_total:
                        errors.append(
                            f"{raw_file}: call[{c_idx}] wall_ms={wall_ms:.2f} < 0.5 * server_ms={srv_total:.2f}"
                        )

                if not isinstance(call.get("prompt_tokens"), int) or call["prompt_tokens"] <= 0:
                    errors.append(f"{raw_file}: call[{c_idx}] invalid prompt_tokens")
                if not isinstance(call.get("completion_tokens"), int) or call["completion_tokens"] < 1:
                    errors.append(f"{raw_file}: call[{c_idx}] invalid completion_tokens")

            sum_p_tok = sum(c.get("prompt_tokens", 0) for c in calls if isinstance(c, dict) and isinstance(c.get("prompt_tokens"), int))
            sum_c_tok = sum(c.get("completion_tokens", 0) for c in calls if isinstance(c, dict) and isinstance(c.get("completion_tokens"), int))
            sum_wall = sum(float(c.get("wall_ms", 0.0) or 0.0) for c in calls if isinstance(c, dict))
            if row.get("prompt_tokens") != sum_p_tok:
                errors.append(f"{raw_file}: row prompt_tokens={row.get('prompt_tokens')} != sum(calls)={sum_p_tok}")
            if row.get("completion_tokens") != sum_c_tok:
                errors.append(f"{raw_file}: row completion_tokens={row.get('completion_tokens')} != sum(calls)={sum_c_tok}")
            if float(row.get("wall_ms", 0.0) or 0.0) + 0.05 < sum_wall:
                errors.append(f"{raw_file}: row wall_ms={row.get('wall_ms')} < sum(calls)={sum_wall:.4f}")

    return rows, errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verify real benchmark raw traces and scored rows.")
    parser.add_argument("--results-dir", type=Path, default=Path("results"), help="Path to results directory")
    parser.add_argument("--scored-rows", type=Path, default=None, help="Optional path to scored_rows.jsonl")
    args = parser.parse_args(argv)

    rows, errors = verify_scored_rows(args.results_dir, args.scored_rows)
    if errors:
        print(f"VERIFICATION FAILED ({len(errors)} error(s)) — refusing report:", file=sys.stderr)
        for err in errors[:50]:
            print(f"  - {err}", file=sys.stderr)
        if len(errors) > 50:
            print(f"  ... and {len(errors) - 50} more errors.", file=sys.stderr)
        return 1

    print(f"VERIFICATION PASSED: {len(rows)} scored row(s) verified against raw files.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
