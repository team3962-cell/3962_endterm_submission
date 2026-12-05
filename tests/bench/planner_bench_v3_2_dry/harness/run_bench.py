#!/usr/bin/env python3
"""Constrained-decoding planner benchmark runner for llama.cpp and Gemini."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import random
from email.utils import parsedate_to_datetime
from datetime import datetime, timezone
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
]
MAX_TURNS = 6
LAYER_MARKER_RE = re.compile(r"^===\s*(LAYER\s+\d+:\s+[A-Z0-9_]+)\s*===\s*$")
CHECK_REG_RE = re.compile(r"^check_registry\((<name_[1-9][0-9]*>)\)$")

class RateLimited(Exception):
    pass

_LAST_CLOUD_REQUEST = 0.0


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


# DRY ("don't repeat yourself") sampler presets for llama.cpp, sent per request (no server restart).
# llama.cpp defaults: dry_base 1.75, dry_allowed_length 2, dry_penalty_last_n -1, breakers newline : " *.
DRY_PRESETS: dict[str, dict[str, Any]] = {
    "none": {},
    "dry08": {"dry_multiplier": 0.8, "dry_base": 1.75, "dry_allowed_length": 2, "dry_penalty_last_n": -1,
              "dry_sequence_breakers": ["\n", ":", "\"", "*"]},
}
DRY_SETTINGS: dict[str, Any] = {}  # set by main() from --dry


def _call_chat_completion(
    model_cfg: dict[str, Any],
    messages: list[dict[str, str]],
    endpoint: str,
    gbnf_text: str,
    schema_obj: dict[str, Any],
    seed: int,
    timeout_s: int,
    skip_cloud_seed: bool = False,
    request_rate: float = 1000.0,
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
            "seed": seed,
            "cache_prompt": True,
            "grammar": gbnf_text,
        }
        if model_cfg.get("max_tokens") is not None:
            payload["max_tokens"] = int(model_cfg["max_tokens"])
        payload.update(DRY_SETTINGS)
    elif provider == "gemini_openai":
        api_key_env = model_cfg.get("api_key_env", "GEMINI_API_KEY")
        api_key = os.environ.get(api_key_env, "").strip()
        if not api_key:
            raise RuntimeError(f"Environment variable {api_key_env} is not set.")
        url = _resolve_gemini_native_url(model_cfg)
        headers["x-goog-api-key"] = api_key
        payload = _build_gemini_native_payload(
            model_cfg=model_cfg,
            messages=messages,
            schema_obj=schema_obj,
            seed=seed,
            skip_cloud_seed=skip_cloud_seed,
        )
    else:
        raise ValueError(f"Unsupported provider: {provider!r}")

    import requests  # Lazy import so --help and offline tools work without network deps.

    last_err: Exception | None = None
    for attempt in range(8 if provider == "gemini_openai" else 3):
        try:
            global _LAST_CLOUD_REQUEST
            if provider == "gemini_openai":
                interval = 60.0 / max(request_rate, 0.01)
                wait = interval - (time.monotonic() - _LAST_CLOUD_REQUEST)
                if wait > 0:
                    time.sleep(wait)
                _LAST_CLOUD_REQUEST = time.monotonic()
            resp = requests.post(url, headers=headers, json=payload, timeout=timeout_s)
            if provider == "gemini_openai" and resp.status_code in (429, 503):
                if attempt == 7:
                    raise RateLimited(f"Gemini HTTP {resp.status_code} after 8 attempts")
                retry_after = resp.headers.get("Retry-After")
                try:
                    if retry_after:
                        try:
                            delay = float(retry_after)
                        except ValueError:
                            retry_at = parsedate_to_datetime(retry_after)
                            delay = max(0.0, (retry_at - datetime.now(timezone.utc)).total_seconds())
                    else:
                        delay = min(300.0, 10.0 * (2 ** attempt))
                except ValueError:
                    delay = min(300.0, 10.0 * (2 ** attempt))
                time.sleep(min(300.0, delay) + random.uniform(0.0, min(1.0, delay * 0.1)))
                continue
            if provider != "gemini_openai" and resp.status_code in (502, 503, 504) and attempt < 2:
                time.sleep(2.0 * (attempt + 1))
                continue
            if not resp.ok:
                raise RuntimeError(f"HTTP {resp.status_code} calling {url}: {resp.text[:600]}")
            data = resp.json()
            if provider == "gemini_openai":
                candidates = data.get("candidates") or [{}]
                parts = (candidates[0].get("content") or {}).get("parts") or []
                text = "".join(
                    part.get("text", "")
                    for part in parts
                    if isinstance(part, dict) and not part.get("thought", False) and "text" in part
                )
                usage_meta = data.get("usageMetadata") or {}
                candidate_tokens = int(usage_meta.get("candidatesTokenCount") or 0)
                thought_tokens = int(usage_meta.get("thoughtsTokenCount") or 0)
                return {
                    "choices": [{
                        "message": {"role": "assistant", "content": text},
                        "finish_reason": candidates[0].get("finishReason"),
                    }],
                    "usage": {
                        "prompt_tokens": int(usage_meta.get("promptTokenCount") or 0),
                        "completion_tokens": candidate_tokens + thought_tokens,
                        "candidates_tokens": candidate_tokens,
                        "thoughts_tokens": thought_tokens,
                    },
                }
            return data
        except requests.RequestException as exc:
            last_err = exc
            if attempt < (7 if provider == "gemini_openai" else 2):
                time.sleep(1.5 * (attempt + 1))
                continue
            raise RuntimeError(f"HTTP error calling {url}: {exc}") from exc
    raise RuntimeError(f"Request failed: {last_err}")


def _resolve_gemini_native_url(model_cfg: dict[str, Any]) -> str:
    base_url = model_cfg.get("base_url", "")
    if ":generateContent" in base_url and "openai" not in base_url:
        return base_url
    model_name = (
        model_cfg.get("model_name", model_cfg["id"])
        .removeprefix("models/")
        .removeprefix("google/")
    )
    return f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent"


def _build_gemini_native_payload(
    model_cfg: dict[str, Any],
    messages: list[dict[str, str]],
    schema_obj: dict[str, Any],
    seed: int,
    skip_cloud_seed: bool = False,
) -> dict[str, Any]:
    if not messages or messages[0].get("role") != "system" or not messages[0].get("content", "").strip():
        raise ValueError("Gemini request requires the complete system prompt as the first message.")

    system_parts: list[dict[str, str]] = []
    contents: list[dict[str, Any]] = []
    for message in messages:
        role = message.get("role", "")
        part = {"text": message.get("content", "")}
        if role == "system":
            system_parts.append(part)
        elif role == "assistant":
            contents.append({"role": "model", "parts": [part]})
        else:
            contents.append({"role": "user", "parts": [part]})

    generation_config: dict[str, Any] = {
        "temperature": model_cfg.get("temperature", 0.2),
        "topP": model_cfg.get("top_p", 0.95),
        "responseMimeType": "application/json",
        "responseJsonSchema": schema_obj,
    }
    # Gemini thinking tokens count against maxOutputTokens. Omit the limit unless
    # a model configuration explicitly sets one, so thinking cannot starve the plan.
    if model_cfg.get("max_tokens") is not None:
        generation_config["maxOutputTokens"] = int(model_cfg["max_tokens"])
    if not skip_cloud_seed:
        generation_config["seed"] = int(seed)

    extra = model_cfg.get("extra_body") or {}
    effort = extra.get("reasoning_effort")
    if effort:
        generation_config["thinkingConfig"] = {"thinkingLevel": str(effort).upper()}
    elif "thinkingConfig" in extra:
        generation_config["thinkingConfig"] = extra["thinkingConfig"]

    return {
        "systemInstruction": {"parts": system_parts},
        "contents": contents,
        "generationConfig": generation_config,
    }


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
    request_rate: float = 1000.0,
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
                request_rate=request_rate,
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
                    "finish_reason": choice.get("finish_reason"),
                    "candidates_tokens": usage.get("candidates_tokens"),
                    "thoughts_tokens": usage.get("thoughts_tokens"),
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
    except RateLimited as exc:
        total_s = time.perf_counter() - t0
        record = {"status": "rate_limited", "error_type": "rate_limited", "error_message": str(exc),
                  "model_id": model_cfg["id"], "variant": variant, "case_id": case["id"],
                  "tier": case["tier"], "category": case["category"], "complexity": case.get("complexity"),
                  "rep": rep, "seed": seed, "turns": turns, "turn_count": len(turns),
                  "prompt_tokens": total_prompt_tokens, "completion_tokens": total_completion_tokens,
                  "wall_seconds": round(total_s, 4)}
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

    # `None` explicitly marks runs made without an output-token cap.
    record["output_cap"] = model_cfg.get("max_tokens")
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
    request_rate: float = 1000.0,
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
                    if existing.get("status") in ("ok", "rate_limited"):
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
                    request_rate=request_rate,
                )
                rec["dry"] = dict(DRY_SETTINGS)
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
    parser = argparse.ArgumentParser(description="Run planner benchmark v3.")
    parser.add_argument("--model", required=True, help="Model id from models.json.")
    parser.add_argument("--dry-run", action="store_true", help="Print the first request body for one case; do not send it.")
    parser.add_argument("--request-rate", type=float, default=1000.0, help="Cloud requests per minute (default 1000).")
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
        "--variants",
        nargs="+",
        default=None,
        help="Optional explicit variant list (overrides default phase variant selection).",
    )
    parser.add_argument("--reps", type=int, default=None, help="Override repetitions per case.")
    parser.add_argument("--timeout", type=int, default=180, help="HTTP request timeout in seconds.")
    parser.add_argument(
        "--results-dir", type=Path, default=PACKAGE_ROOT / "results",
        help="Directory for raw and report outputs (default: package results/).",
    )
    parser.add_argument("--dry", choices=sorted(DRY_PRESETS), default="none",
                        help="DRY sampler preset (llama.cpp only). Results go to results/raw_dry/<preset>/ "
                             "unless --results-dir is given.")
    parser.add_argument("--subset", choices=["all", "focus"], default="all",
                        help="focus = cases where this model hit max_tokens in first_attempts/ on any rep, plus "
                             "cases whose expected plan uses the same tool twice (where DRY can do harm)")
    parser.add_argument("--overwrite", action="store_true", help="Re-run even if valid cached raw JSON exists.")
    parser.add_argument(
        "--skip-cloud-seed",
        action="store_true",
        help="Omit the seed from Gemini generationConfig if the endpoint rejects it.",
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

    variants = args.variants or model_cfg.get("variants", ["v0_baseline"])
    cases = load_cases(args.cases)
    if args.dry != "none":
        if model_cfg["provider"] != "llama_cpp":
            print("ERROR: --dry applies to llama.cpp models only.", file=sys.stderr)
            return 2
        DRY_SETTINGS.update(DRY_PRESETS[args.dry])
        if args.results_dir == PACKAGE_ROOT / "results":
            args.results_dir = PACKAGE_ROOT / "results" / "raw_dry" / args.dry
    if args.subset == "focus":
        from dry_subset import focus_case_ids
        keep = focus_case_ids(PACKAGE_ROOT, args.model, variants, cases, int(model_cfg.get("max_tokens") or 1024))
        cases = [c for c in cases if c["id"] in keep]
        print(f"focus subset: {len(cases)} cases")
    if args.dry_run:
        case = cases[0]
        messages = load_prompt_messages(variants[0], case["planner_input"])
        if model_cfg["provider"] == "gemini_openai":
            url = _resolve_gemini_native_url(model_cfg)
            body = _build_gemini_native_payload(
                model_cfg=model_cfg,
                messages=messages,
                schema_obj=json.loads((PACKAGE_ROOT / "grammar" / "dag.schema.json").read_text(encoding="utf-8")),
                seed=1000,
                skip_cloud_seed=args.skip_cloud_seed,
            )
        else:
            url = args.endpoint
            body = {"model": model_cfg.get("model_name", model_cfg["id"]), "messages": messages,
                    "temperature": model_cfg.get("temperature", 0.2), "top_p": model_cfg.get("top_p", 0.95)}
            if model_cfg.get("max_tokens") is not None:
                body["max_tokens"] = int(model_cfg["max_tokens"])
            body.update({"seed": 1000, "cache_prompt": True})
            body["grammar"] = (PACKAGE_ROOT / "grammar" / "dag.gbnf").read_text(encoding="utf-8")
            body.update(DRY_SETTINGS)
        print(json.dumps({"case_id": case["id"], "endpoint": url, "messages": messages, "request_body": body}, indent=2))
        return 0
    run_suite(model_cfg, variants, cases, args.reps or 3, args.endpoint, args.timeout,
              overwrite=args.overwrite, results_dir=args.results_dir, request_rate=args.request_rate,
              skip_cloud_seed=args.skip_cloud_seed)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
