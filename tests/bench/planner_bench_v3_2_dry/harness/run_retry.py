#!/usr/bin/env python3
"""Run the product's single-retry planner pass over saved first-attempt runs."""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

PACKAGE_ROOT = Path(__file__).resolve().parent.parent
HARNESS_DIR = Path(__file__).resolve().parent
VENDOR_DIR = PACKAGE_ROOT / "vendor"
for _p in (str(HARNESS_DIR), str(VENDOR_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from access_layer.dag import DictEntry  # noqa: E402
from access_layer.front.planner import _TurnError, _validate_turn  # noqa: E402
from run_bench import (  # noqa: E402
    MAX_TURNS,
    _atomic_write_json,
    _call_chat_completion,
    _simulate_ask_user_reply,
    _simulate_lookup_reply,
    load_cases,
    load_models,
    load_prompt_messages,
)
from score import _build_dict_entries, parse_planner_output, score_case_run  # noqa: E402

RETRY_HINT = "Output EXACTLY ONE valid YAML document matching the protocol."


def _entries_for_validation(case: dict[str, Any]) -> tuple[list[DictEntry], dict[str, DictEntry]]:
    entries_map = _build_dict_entries(case.get("dict", {}))
    for meta in case.get("lookup", {}).get("registry", {}).values():
        for key in ("address", "choice"):
            ph = meta.get(key)
            if isinstance(ph, str) and ph.startswith("<") and ph not in entries_map:
                entries_map[ph] = DictEntry(
                    placeholder=ph,
                    value="0x" + "0" * 40,
                    origins={"address_book"},
                )
    return list(entries_map.values()), entries_map


def classify_first_attempt(
    case: dict[str, Any],
    rec: dict[str, Any],
) -> tuple[dict[str, Any], bool, bool, str | None]:
    """Rescore a first-attempt record and decide if the product would retry it.

    Returns (new_score, retry_needed, rescued_by_checker, retry_error).
    """
    old_valid = bool((rec.get("score") or {}).get("valid"))
    new_score = score_case_run(case, rec)
    if new_score.get("valid"):
        return new_score, False, (not old_valid), None

    turns = rec.get("turns") or []
    if not turns:
        return new_score, False, False, None

    final_raw = turns[-1].get("raw_text", "")
    entries, entries_map = _entries_for_validation(case)
    attachments = set(case.get("attachments", []))
    try:
        _validate_turn(final_raw, entries, entries_map, {}, attachments, "")
    except _TurnError as exc:
        return new_score, True, False, str(exc)
    except Exception:
        # Product-level ModuleError (e.g. planner_error) is not retried.
        return new_score, False, False, None

    # Final turn passed _validate_turn (e.g. protocol_skipped_lookup with a valid error/dag);
    # the product does not retry valid refusals or protocol-only benchmark checks.
    ft = str(new_score.get("failure_type", ""))
    if ft.startswith("protocol_"):
        return new_score, False, False, None

    # Fallback for any non-protocol score.py failure not caught by _validate_turn.
    return new_score, True, False, str(new_score.get("failure_detail") or ft)


def build_retry_messages(
    case: dict[str, Any],
    variant: str,
    rec: dict[str, Any],
    retry_error: str,
) -> list[dict[str, str]]:
    """Rebuild the exact conversation up to the failed reply, plus the retry prompt."""
    messages = load_prompt_messages(variant, case["planner_input"])
    turns = rec.get("turns") or []

    for t in turns[:-1]:
        raw_text = t.get("raw_text", "")
        messages.append({"role": "assistant", "content": raw_text})
        parsed = t.get("parsed")
        if parsed is None:
            parsed, _ = parse_planner_output(raw_text)
        if isinstance(parsed, dict):
            action = parsed.get("action")
            if action == "lookup":
                sys_reply = _simulate_lookup_reply(case, parsed)
                messages.append({"role": "user", "content": sys_reply})
            elif action == "ask_user":
                sys_reply = _simulate_ask_user_reply(case, parsed)
                messages.append({"role": "user", "content": sys_reply})

    failed_raw = turns[-1].get("raw_text", "")
    messages.append({"role": "assistant", "content": failed_raw})
    messages.append(
        {
            "role": "user",
            "content": f"Your previous output was invalid: {retry_error}. {RETRY_HINT}",
        }
    )
    return messages


def run_retry_case(
    model_cfg: dict[str, Any],
    variant: str,
    case: dict[str, Any],
    first_rec: dict[str, Any],
    first_rescore: dict[str, Any],
    retry_error: str,
    endpoint: str,
    gbnf_text: str,
    schema_obj: dict[str, Any],
    timeout_s: int,
) -> dict[str, Any]:
    """Execute one retry (and any follow-up lookup/ask_user turns) for a failed first attempt."""
    messages = build_retry_messages(case, variant, first_rec, retry_error)
    rep = int(first_rec.get("rep", 0))
    seed = int(first_rec.get("seed", 1000 + rep))
    first_turns = list(first_rec.get("turns") or [])
    max_new_turns = max(1, MAX_TURNS - (len(first_turns) - 1))

    retry_turns: list[dict[str, Any]] = []
    total_prompt_tokens = 0
    total_completion_tokens = 0
    t0 = time.perf_counter()
    status = "ok"
    err_type: str | None = None
    err_msg: str | None = None

    try:
        for step in range(max_new_turns):
            turn_idx = len(first_turns) + step
            t_turn = time.perf_counter()
            raw_json = _call_chat_completion(
                model_cfg=model_cfg,
                messages=messages,
                endpoint=endpoint,
                gbnf_text=gbnf_text,
                schema_obj=schema_obj,
                seed=seed,
                timeout_s=timeout_s,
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
            retry_turns.append(
                {
                    "turn": turn_idx,
                    "raw_text": raw_text,
                    "parsed": parsed,
                    "parse_error": parse_err,
                    "prompt_tokens": ptok,
                    "completion_tokens": ctok,
                    "finish_reason": choice.get("finish_reason"),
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
    except Exception as exc:
        status = "error"
        err_type = "runtime_error"
        err_msg = str(exc)

    total_s = time.perf_counter() - t0
    effective_turns = first_turns[:-1] + retry_turns if retry_turns else first_turns
    combined_for_score = {
        "status": status,
        "error_type": err_type,
        "error_message": err_msg,
        "turns": effective_turns,
    }
    new_score = score_case_run(case, combined_for_score)

    return {
        "status": status,
        "model_id": model_cfg["id"],
        "variant": variant,
        "case_id": case["id"],
        "tier": case["tier"],
        "category": case["category"],
        "complexity": case.get("complexity"),
        "rep": rep,
        "seed": seed,
        "retry_needed": True,
        "rescued_by_checker": False,
        "retry_error": retry_error,
        "first_attempt": first_rec,
        "first_attempt_rescore": first_rescore,
        "retry_turns": retry_turns,
        "turns": effective_turns,
        "turn_count": len(effective_turns),
        "prompt_tokens": total_prompt_tokens,
        "completion_tokens": total_completion_tokens,
        "wall_seconds": round(total_s, 4),
        "score": new_score,
        **({"error_type": err_type, "error_message": err_msg} if err_type else {}),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Run single-retry pass on planner_bench_v3 first attempts.")
    parser.add_argument("--model", required=True, help="Local model id from models.json.")
    parser.add_argument("--variant", default=None, help="Optional single variant (default: all configured for model).")
    parser.add_argument("--dry-run", type=int, default=None, metavar="N", help="Print first N retry message lists and exit.")
    parser.add_argument(
        "--endpoint",
        default="http://127.0.0.1:8080/v1/chat/completions",
        help="llama-server OpenAI-compatible completions URL.",
    )
    parser.add_argument("--timeout", type=int, default=180, help="HTTP request timeout in seconds.")
    parser.add_argument(
        "--first-attempts-dir",
        type=Path,
        default=(PACKAGE_ROOT.parent / "planner_bench_v3_1_retry" / "first_attempts") / "raw",
        help="Directory containing saved first-attempt JSONs.",
    )
    parser.add_argument(
        "--results-dir",
        type=Path,
        default=PACKAGE_ROOT / "results",
        help="Directory for raw_retry outputs (default: package results/).",
    )
    args = parser.parse_args()

    models = load_models()
    if args.model not in models:
        print(f"ERROR: Unknown model {args.model!r}. Valid IDs: {sorted(models.keys())}", file=sys.stderr)
        return 2
    model_cfg = models[args.model]
    if model_cfg.get("provider") != "llama_cpp":
        print(f"ERROR: Model {args.model!r} is not a local llama_cpp model; Gemini is not re-run.", file=sys.stderr)
        return 2

    variants = [args.variant] if args.variant else list(model_cfg.get("variants", ["v0_baseline"]))
    cases = {c["id"]: c for c in load_cases(PACKAGE_ROOT / "dataset" / "cases.jsonl")}

    if args.dry_run is not None:
        printed = 0
        dry_samples: list[dict[str, Any]] = []
        for variant in variants:
            src_dir = args.first_attempts_dir / args.model / variant
            if not src_dir.is_dir():
                continue
            for path in sorted(src_dir.glob("*.json")):
                if printed >= args.dry_run:
                    break
                rec = json.loads(path.read_text(encoding="utf-8"))
                case = cases[rec["case_id"]]
                _, retry_needed, _, retry_error = classify_first_attempt(case, rec)
                if not retry_needed or retry_error is None:
                    continue
                msgs = build_retry_messages(case, variant, rec, retry_error)
                dry_samples.append(
                    {
                        "model_id": args.model,
                        "variant": variant,
                        "case_id": rec["case_id"],
                        "rep": rec.get("rep", 0),
                        "seed": rec.get("seed", 1000 + int(rec.get("rep", 0))),
                        "retry_error": retry_error,
                        "messages": msgs,
                    }
                )
                printed += 1
            if printed >= args.dry_run:
                break
        print(json.dumps(dry_samples, indent=2))
        return 0

    gbnf_text = (PACKAGE_ROOT / "grammar" / "dag.gbnf").read_text(encoding="utf-8")
    schema_obj = json.loads((PACKAGE_ROOT / "grammar" / "dag.schema.json").read_text(encoding="utf-8"))

    for variant in variants:
        src_dir = args.first_attempts_dir / args.model / variant
        if not src_dir.is_dir():
            print(f"WARNING: missing first_attempts directory {src_dir}", file=sys.stderr)
            continue
        out_dir = args.results_dir / "raw_retry" / args.model / variant
        files = sorted(src_dir.glob("*.json"))
        total = len(files)
        for idx, path in enumerate(files, start=1):
            rec = json.loads(path.read_text(encoding="utf-8"))
            case = cases[rec["case_id"]]
            rep = int(rec.get("rep", 0))
            out_path = out_dir / f"{case['id']}__rep{rep}.json"

            if out_path.exists():
                existing = json.loads(out_path.read_text(encoding="utf-8"))
                if existing.get("status") == "ok":
                    continue

            new_score, retry_needed, rescued, retry_error = classify_first_attempt(case, rec)
            if not retry_needed:
                payload = {
                    "status": "ok",
                    "model_id": model_cfg["id"],
                    "variant": variant,
                    "case_id": case["id"],
                    "tier": case["tier"],
                    "category": case["category"],
                    "complexity": case.get("complexity"),
                    "rep": rep,
                    "seed": int(rec.get("seed", 1000 + rep)),
                    "retry_needed": False,
                    "rescued_by_checker": rescued,
                    "first_attempt": rec,
                    "first_attempt_rescore": new_score,
                    "retry_turns": [],
                    "turns": rec.get("turns", []),
                    "turn_count": rec.get("turn_count", len(rec.get("turns", []))),
                    "prompt_tokens": 0,
                    "completion_tokens": 0,
                    "wall_seconds": 0.0,
                    "score": new_score,
                }
                _atomic_write_json(out_path, payload)
                continue

            assert retry_error is not None
            out_rec = run_retry_case(
                model_cfg=model_cfg,
                variant=variant,
                case=case,
                first_rec=rec,
                first_rescore=new_score,
                retry_error=retry_error,
                endpoint=args.endpoint,
                gbnf_text=gbnf_text,
                schema_obj=schema_obj,
                timeout_s=args.timeout,
            )
            _atomic_write_json(out_path, out_rec)
            sc = out_rec["score"]
            print(
                f"[{idx}/{total}] {args.model} | {variant} | {case['id']} rep={rep} -> "
                f"valid={sc['valid']} correct={sc['correct']} ({sc['failure_type']}) "
                f"{out_rec['wall_seconds']:.2f}s"
            )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
