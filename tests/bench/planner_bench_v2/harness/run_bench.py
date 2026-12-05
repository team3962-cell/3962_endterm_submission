#!/usr/bin/env python3
"""Constrained-decoding planner benchmark runner for llama.cpp and Gemini."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from pathlib import Path
from typing import Any

PACKAGE_ROOT = Path(__file__).resolve().parent.parent
HARNESS_DIR = Path(__file__).resolve().parent
if str(HARNESS_DIR) not in sys.path:
    sys.path.insert(0, str(HARNESS_DIR))

from score import parse_planner_output, score_case_run  # noqa: E402

PILOT_CASE_IDS = [
    "seed-easy-01",
    "seed-easy-02",
    "seed-easy-04",
    "seed-med-01",
    "seed-med-06",
    "seed-med-07",
    "seed-hard-01",
    "seed-hard-02",
    "seed-hard-04",
]
ALL_VARIANTS = [
    "v0_baseline",
    "v1_small_model",
    "v2_reasoning_first",
    "v3_layered",
    "v4_small_model_reasoning",
]
MAX_TURNS = 6
LAYER_MARKER_RE = re.compile(r"^===\s*(LAYER\s+\d+:\s+[A-Z0-9_]+)\s*===\s*$")
CHECK_REG_RE = re.compile(r"^check_registry\((<name_[1-9][0-9]*>)\)$")


def load_models(models_path: Path | None = None) -> dict[str, dict[str, Any]]:
    path = models_path or (PACKAGE_ROOT / "models.json")
    data = json.loads(path.read_text(encoding="utf-8"))
    return {m["id"]: m for m in data["models"]}


def load_cases(cases_path: Path) -> list[dict[str, Any]]:
    cases: list[dict[str, Any]] = []
    for line in cases_path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            cases.append(json.loads(line))
    return cases


def load_prompt_messages(variant: str, planner_input: str) -> list[dict[str, str]]:
    """Build initial OpenAI chat messages for the given prompt variant and case input."""
    prompt_path = PACKAGE_ROOT / "prompts" / f"{variant}.txt"
    if not prompt_path.exists():
        raise FileNotFoundError(
            f"Prompt file missing: {prompt_path}. "
            "(Note: prompts/v0_baseline.txt must be copied into place before running.)"
        )
    text = prompt_path.read_text(encoding="utf-8")

    if variant != "v3_layered":
        return [
            {"role": "system", "content": text.strip()},
            {"role": "user", "content": planner_input.strip()},
        ]

    # Parse layered prompt sections marked by === LAYER ... ===
    sections: list[tuple[str, str]] = []
    current_label: str | None = None
    buf: list[str] = []
    for line in text.splitlines():
        m = LAYER_MARKER_RE.match(line.strip())
        if m:
            if current_label is not None:
                sections.append((current_label, "\n".join(buf).strip()))
            current_label = m.group(1)
            buf = []
        else:
            buf.append(line)
    if current_label is not None:
        sections.append((current_label, "\n".join(buf).strip()))

    messages: list[dict[str, str]] = []
    reminder = ""
    for label, content in sections:
        if label.startswith("LAYER 1: SYSTEM"):
            messages.append({"role": "system", "content": content})
        elif label == "LAYER 2: USER_REF" or label.endswith("_USER"):
            messages.append({"role": "user", "content": content})
        elif label == "LAYER 2: ASSISTANT_ACK" or label.endswith("_ASSISTANT"):
            messages.append({"role": "assistant", "content": content})
        elif label == "LAYER 4: REMINDER":
            reminder = content
        else:
            raise ValueError(f"Unrecognized v3_layered section marker: {label!r}")

    turn1_user = planner_input.strip()
    if reminder:
        turn1_user = f"{turn1_user}\n\n{reminder}"
    messages.append({"role": "user", "content": turn1_user})
    return messages


def _call_chat_completion(
    model_cfg: dict[str, Any],
    messages: list[dict[str, str]],
    endpoint: str,
    gbnf_text: str,
    schema_obj: dict[str, Any],
    seed: int,
    timeout_s: int,
    skip_cloud_seed: bool = False,
) -> dict[str, Any]:
    """Perform one constrained chat completion call with basic retry on transient errors."""
    provider = model_cfg["provider"]
    headers = {"Content-Type": "application/json"}

    if provider == "llama_cpp":
        url = endpoint
        payload: dict[str, Any] = {
            "messages": messages,
            "temperature": model_cfg.get("temperature", 0.2),
            "top_p": model_cfg.get("top_p", 0.95),
            "max_tokens": model_cfg.get("max_tokens", 1024),
            "seed": seed,
            "cache_prompt": True,
            "grammar": gbnf_text,
        }
    elif provider == "gemini_openai":
        api_key_env = model_cfg.get("api_key_env", "GEMINI_API_KEY")
        api_key = os.environ.get(api_key_env, "").strip()
        if not api_key:
            raise RuntimeError(f"Environment variable {api_key_env} is not set.")
        url = model_cfg["base_url"]
        headers["Authorization"] = f"Bearer {api_key}"
        payload = {
            "model": model_cfg["model_name"],
            "messages": messages,
            "temperature": model_cfg.get("temperature", 0.2),
            "top_p": model_cfg.get("top_p", 0.95),
            "max_tokens": model_cfg.get("max_tokens", 1024),
            "response_format": {
                "type": "json_schema",
                "json_schema": {
                    "name": "planner_turn",
                    "strict": True,
                    "schema": schema_obj,
                },
            },
        }
        if not skip_cloud_seed:
            payload["seed"] = seed
        if "extra_body" in model_cfg:
            payload.update(model_cfg["extra_body"])
    else:
        raise ValueError(f"Unsupported provider: {provider!r}")

    import requests  # Lazy import so --help and offline tools work without network deps.

    last_err: Exception | None = None
    for attempt in range(3):
        try:
            resp = requests.post(url, headers=headers, json=payload, timeout=timeout_s)
            if resp.status_code in (429, 502, 503, 504) and attempt < 2:
                time.sleep(2.0 * (attempt + 1))
                continue
            resp.raise_for_status()
            return resp.json()
        except requests.RequestException as exc:
            last_err = exc
            if attempt < 2:
                time.sleep(1.5 * (attempt + 1))
                continue
            raise RuntimeError(f"HTTP error calling {url}: {exc}") from exc
    raise RuntimeError(f"Request failed: {last_err}")


def _simulate_lookup_reply(case: dict[str, Any], parsed: dict[str, Any]) -> str:
    registry = case.get("lookup", {}).get("registry", {})
    lines = ["<registry>"]
    for call in parsed.get("calls", []):
        m = CHECK_REG_RE.match(str(call).strip())
        if not m:
            continue
        name_ph = m.group(1)
        entry = registry.get(name_ph, {"status": "NONE"})
        status = entry.get("status", "NONE")
        if status == "FOUND":
            lines.append(f"{name_ph}: {entry['address']}")
        elif status == "MULTIPLE":
            opts = " | ".join(entry.get("options", []))
            lines.append(f"{name_ph}: MULTIPLE {opts}")
        else:
            lines.append(f"{name_ph}: NONE")
    lines.append("</registry>")
    return "\n".join(lines)


def _simulate_ask_user_reply(case: dict[str, Any], parsed: dict[str, Any]) -> str:
    registry = case.get("lookup", {}).get("registry", {})
    lines = ["<choice>"]
    for q in parsed.get("questions", []):
        opts = list(q.get("options", []))
        q_text = str(q.get("question", ""))
        matched_name = None
        for name_ph, meta in registry.items():
            if meta.get("status") == "MULTIPLE":
                if meta.get("options") == opts or name_ph in q_text:
                    matched_name = name_ph
                    break
        if matched_name is not None:
            lines.append(f"{matched_name}: {registry[matched_name]['choice']}")
    lines.append("</choice>")
    return "\n".join(lines)


def run_single_case(
    model_cfg: dict[str, Any],
    variant: str,
    case: dict[str, Any],
    rep: int,
    endpoint: str,
    gbnf_text: str,
    schema_obj: dict[str, Any],
    timeout_s: int,
    skip_cloud_seed: bool = False,
) -> dict[str, Any]:
    """Execute one multi-turn benchmark run for (model, variant, case, rep)."""
    messages = load_prompt_messages(variant, case["planner_input"])
    seed = 1000 + rep
    turns: list[dict[str, Any]] = []
    total_prompt_tokens = 0
    total_completion_tokens = 0
    t0 = time.perf_counter()

    try:
        for turn_idx in range(1, MAX_TURNS + 1):
            t_turn = time.perf_counter()
            raw_json = _call_chat_completion(
                model_cfg=model_cfg,
                messages=messages,
                endpoint=endpoint,
                gbnf_text=gbnf_text,
                schema_obj=schema_obj,
                seed=seed,
                timeout_s=timeout_s,
                skip_cloud_seed=skip_cloud_seed,
            )
            turn_s = time.perf_counter() - t_turn

            choice = (raw_json.get("choices") or [{}])[0]
            raw_text = (choice.get("message") or {}).get("content") or ""
            usage = raw_json.get("usage") or {}
            timings = raw_json.get("timings") or {}
            ptok = int(usage.get("prompt_tokens") or timings.get("prompt_n") or 0)
            ctok = int(usage.get("completion_tokens") or timings.get("predicted_n") or 0)
            total_prompt_tokens += ptok
            total_completion_tokens += ctok

            parsed, parse_err = parse_planner_output(raw_text)
            turns.append(
                {
                    "turn": turn_idx,
                    "raw_text": raw_text,
                    "parsed": parsed,
                    "parse_error": parse_err,
                    "prompt_tokens": ptok,
                    "completion_tokens": ctok,
                    "wall_seconds": round(turn_s, 4),
                }
            )

            if parsed is None:
                break
            action = parsed.get("action")
            if action in ("dag", "error"):
                break
            if action == "lookup":
                sys_reply = _simulate_lookup_reply(case, parsed)
            elif action == "ask_user":
                sys_reply = _simulate_ask_user_reply(case, parsed)
            else:
                break

            messages.append({"role": "assistant", "content": raw_text})
            messages.append({"role": "user", "content": sys_reply})

        total_s = time.perf_counter() - t0
        record: dict[str, Any] = {
            "status": "ok",
            "model_id": model_cfg["id"],
            "variant": variant,
            "case_id": case["id"],
            "tier": case["tier"],
            "category": case["category"],
            "rep": rep,
            "seed": seed,
            "turns": turns,
            "turn_count": len(turns),
            "prompt_tokens": total_prompt_tokens,
            "completion_tokens": total_completion_tokens,
            "wall_seconds": round(total_s, 4),
        }
    except Exception as exc:
        total_s = time.perf_counter() - t0
        record = {
            "status": "error",
            "error_type": "runtime_error",
            "error_message": str(exc),
            "model_id": model_cfg["id"],
            "variant": variant,
            "case_id": case["id"],
            "tier": case["tier"],
            "category": case["category"],
            "rep": rep,
            "seed": seed,
            "turns": turns,
            "turn_count": len(turns),
            "prompt_tokens": total_prompt_tokens,
            "completion_tokens": total_completion_tokens,
            "wall_seconds": round(total_s, 4),
        }

    record["score"] = score_case_run(case, record)
    return record


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    tmp.replace(path)


def run_suite(
    model_cfg: dict[str, Any],
    variants: list[str],
    cases: list[dict[str, Any]],
    reps: int,
    endpoint: str,
    timeout_s: int,
    overwrite: bool = False,
    skip_cloud_seed: bool = False,
    results_dir: Path | None = None,
) -> list[dict[str, Any]]:
    """Run (and resume) a batch of variants x cases x reps for one model."""
    out_root = (results_dir or (PACKAGE_ROOT / "results")) / "raw" / model_cfg["id"]
    gbnf_text = (PACKAGE_ROOT / "grammar" / "dag.gbnf").read_text(encoding="utf-8")
    schema_obj = json.loads((PACKAGE_ROOT / "grammar" / "dag.schema.json").read_text(encoding="utf-8"))

    records: list[dict[str, Any]] = []
    total = len(variants) * len(cases) * reps
    done = 0

    for variant in variants:
        for case in cases:
            for rep in range(reps):
                out_path = out_root / variant / f"{case['id']}__rep{rep}.json"
                if out_path.exists() and not overwrite:
                    existing = json.loads(out_path.read_text(encoding="utf-8"))
                    if existing.get("status") == "ok":
                        records.append(existing)
                        done += 1
                        continue

                rec = run_single_case(
                    model_cfg=model_cfg,
                    variant=variant,
                    case=case,
                    rep=rep,
                    endpoint=endpoint,
                    gbnf_text=gbnf_text,
                    schema_obj=schema_obj,
                    timeout_s=timeout_s,
                    skip_cloud_seed=skip_cloud_seed,
                )
                _atomic_write_json(out_path, rec)
                records.append(rec)
                done += 1
                sc = rec["score"]
                print(
                    f"[{done}/{total}] {model_cfg['id']} | {variant} | {case['id']} rep={rep} -> "
                    f"valid={sc['valid']} correct={sc['correct']} ({sc['failure_type']}) "
                    f"{rec['wall_seconds']:.2f}s"
                )
    return records


def main() -> int:
    parser = argparse.ArgumentParser(description="Run constrained planner benchmark v2.")
    parser.add_argument("--model", required=True, help="Model id from models.json.")
    parser.add_argument(
        "--endpoint",
        default="http://127.0.0.1:8080/v1/chat/completions",
        help="llama-server OpenAI-compatible completions URL (ignored for gemini_openai).",
    )
    parser.add_argument(
        "--cases",
        type=Path,
        default=PACKAGE_ROOT / "dataset" / "cases.jsonl",
        help="Full dataset JSONL (fallback to dataset/seed_cases.jsonl only if passed explicitly).",
    )
    parser.add_argument(
        "--phase",
        choices=["pilot", "full", "all"],
        default="all",
        help="pilot = 9 pilot cases x 3 reps x 5 variants (135 calls/model); full = v0_baseline + winner on full dataset; all = both.",
    )
    parser.add_argument(
        "--variants",
        nargs="+",
        default=None,
        help="Optional explicit variant list (overrides default phase variant selection).",
    )
    parser.add_argument("--reps", type=int, default=None, help="Override repetitions per case.")
    parser.add_argument("--timeout", type=int, default=180, help="HTTP request timeout in seconds.")
    parser.add_argument("--overwrite", action="store_true", help="Re-run even if valid cached raw JSON exists.")
    parser.add_argument(
        "--skip-cloud-seed",
        action="store_true",
        help="Omit `seed` field on Gemini OpenAI-compatible requests if rejected by endpoint.",
    )
    args = parser.parse_args()

    models = load_models()
    if args.model not in models:
        print(f"ERROR: Unknown model {args.model!r}. Valid IDs: {sorted(models.keys())}", file=sys.stderr)
        return 2
    model_cfg = models[args.model]

    seed_cases_path = PACKAGE_ROOT / "dataset" / "seed_cases.jsonl"
    if not args.cases.exists():
        print(
            f"ERROR: Dataset file not found: {args.cases}. "
            "Generate dataset/cases.jsonl first or pass --cases dataset/seed_cases.jsonl for smoke testing.",
            file=sys.stderr,
        )
        return 2

    from select_variant import select_winner_for_model  # noqa: E402

    if args.phase in ("pilot", "all"):
        pilot_source = load_cases(args.cases if args.cases.exists() else seed_cases_path)
        pilot_cases = [c for c in pilot_source if c["id"] in PILOT_CASE_IDS]
        if len(pilot_cases) != len(PILOT_CASE_IDS):
            # Fall back to seed_cases.jsonl for pilot IDs if custom --cases subset lacks them
            pilot_cases = [c for c in load_cases(seed_cases_path) if c["id"] in PILOT_CASE_IDS]
        pilot_variants = args.variants or ALL_VARIANTS
        pilot_reps = args.reps if args.reps is not None else 3
        print(f"=== PILOT PHASE: {model_cfg['id']} ({len(pilot_cases)} cases x {pilot_reps} reps x {len(pilot_variants)} variants) ===")
        pilot_records = run_suite(
            model_cfg=model_cfg,
            variants=pilot_variants,
            cases=pilot_cases,
            reps=pilot_reps,
            endpoint=args.endpoint,
            timeout_s=args.timeout,
            overwrite=args.overwrite,
            skip_cloud_seed=args.skip_cloud_seed,
        )
        winner = select_winner_for_model(model_cfg["id"], pilot_records)
        print(f"=== SELECTED WINNER FOR {model_cfg['id']}: {winner['selected_variant']} ===")

    if args.phase in ("full", "all"):
        full_cases = load_cases(args.cases)
        full_reps = args.reps if args.reps is not None else 1
        if args.variants:
            full_variants = args.variants
        else:
            sel_path = PACKAGE_ROOT / "results" / "pilot_selection.json"
            if not sel_path.exists():
                print(
                    f"ERROR: {sel_path} not found. Run --phase pilot or --phase all first, or pass --variants.",
                    file=sys.stderr,
                )
                return 2
            sel_data = json.loads(sel_path.read_text(encoding="utf-8"))
            if model_cfg["id"] not in sel_data:
                print(f"ERROR: No pilot selection recorded for {model_cfg['id']} in {sel_path}.", file=sys.stderr)
                return 2
            winner_variant = sel_data[model_cfg["id"]]["selected_variant"]
            full_variants = ["v0_baseline"] if winner_variant == "v0_baseline" else ["v0_baseline", winner_variant]

        print(f"=== FULL PHASE: {model_cfg['id']} ({len(full_cases)} cases x {full_reps} reps x {full_variants}) ===")
        run_suite(
            model_cfg=model_cfg,
            variants=full_variants,
            cases=full_cases,
            reps=full_reps,
            endpoint=args.endpoint,
            timeout_s=args.timeout,
            overwrite=args.overwrite,
            skip_cloud_seed=args.skip_cloud_seed,
        )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
