"""End-to-end request pipeline ablation (SCREEN -> MASK -> RULES -> MODEL -> GUARD)."""
from __future__ import annotations

import contextlib
import difflib
import json
import re
import sys
import time
from pathlib import Path
from typing import Any, Callable, Iterator, Sequence

from harness.guard import apply_guard
from harness.rules_layer import run_rules_layer
from harness.score import _percentile, _rate_entry
from harness.text_utils import find_must_keep_in_order, tokenize

PIPELINE_STAGES: tuple[str, ...] = ("SCREEN", "MASK", "RULES", "MODEL", "GUARD")

PIPELINE_CONFIGS: dict[str, tuple[str, ...]] = {
    "ALL": ("SCREEN", "MASK", "RULES", "MODEL", "GUARD"),
    "NO_SCREEN": ("MASK", "RULES", "MODEL", "GUARD"),
    "NO_MASK": ("SCREEN", "RULES", "MODEL", "GUARD"),
    "NO_RULES": ("SCREEN", "MASK", "MODEL", "GUARD"),
    "NO_MODEL": ("SCREEN", "MASK", "RULES", "GUARD"),
    "NO_GUARD": ("SCREEN", "MASK", "RULES", "MODEL"),
    "MASK_ONLY": ("MASK",),
    "MASK_RULES": ("MASK", "RULES"),
    "MASK_MODEL": ("MASK", "MODEL"),
    "MODEL_ONLY": ("MODEL",),
    "NONE": (),
}

_ATTACHED_TAIL_RE = re.compile(r"\n\[attached:[^\n]*\]")
_USER_WRAP_RE = re.compile(r"</?user>")


def _ensure_product_src(product_src: Path) -> None:
    src_str = str(product_src.resolve())
    if src_str not in sys.path:
        sys.path.insert(0, src_str)


@contextlib.contextmanager
def _bypass_tagger_screening(tagger_mod: Any, screening_mod: Any) -> Iterator[None]:
    """Temporarily replace screening calls inside `access_layer.front.tagger` with no-ops."""
    orig_screen_secrets = screening_mod.screen_secrets
    orig_screen_injection = screening_mod.screen_injection
    orig_screen_untrusted = screening_mod.screen_untrusted_text
    orig_configure_vocab = screening_mod.configure_vocab

    def _noop_secrets(text: str, *, source: str) -> Any:
        return screening_mod.SecretScreenResult(clean_text=text, redacted=False, findings=())

    def _noop_injection(text: str, *, source: str, classifier: Any = None, **kwargs: Any) -> Any:
        return screening_mod.InjectionScreenResult(
            clean_text=text, suspicious_removed=False, flags=(), score=0.0, language="en"
        )

    def _noop_untrusted(raw_text: str, *, source: str, **kwargs: Any) -> tuple[str, tuple[str, ...]]:
        return str(raw_text), ()

    def _noop_vocab(*args: Any, **kwargs: Any) -> None:
        return None

    screening_mod.screen_secrets = _noop_secrets
    screening_mod.screen_injection = _noop_injection
    screening_mod.screen_untrusted_text = _noop_untrusted
    screening_mod.configure_vocab = _noop_vocab
    try:
        yield
    finally:
        screening_mod.screen_secrets = orig_screen_secrets
        screening_mod.screen_injection = orig_screen_injection
        screening_mod.screen_untrusted_text = orig_screen_untrusted
        screening_mod.configure_vocab = orig_configure_vocab


def demask_text(text: str, entries: Sequence[dict[str, str]]) -> str:
    """Replace tagger placeholders with their original values."""
    if text == "refused":
        return "refused"
    out = text
    for entry in entries:
        out = out.replace(entry["placeholder"], entry["value"])
    return out


def _strip_mask_scaffolding(text: str) -> str:
    """Remove `<user>`, `</user>`, and `[attached: ...]` lines for over-removal comparison."""
    cleaned = _ATTACHED_TAIL_RE.sub("", text)
    cleaned = _USER_WRAP_RE.sub("", cleaned)
    return cleaned


def _compute_over_removal(raw_input: str, out_text: str, entries: Sequence[dict[str, str]], private_spans: Sequence[str]) -> float:
    """Share of non-private characters in `raw_input` missing from de-masked `out_text`."""
    if out_text == "refused":
        return 1.0
    demasked = _strip_mask_scaffolding(demask_text(out_text, entries))
    raw_plain = _USER_WRAP_RE.sub("", raw_input)

    # Mark private character indices in raw_plain
    is_priv = [False] * len(raw_plain)
    for sp in private_spans:
        start = 0
        while True:
            idx = raw_plain.find(sp, start)
            if idx < 0:
                break
            for i in range(idx, idx + len(sp)):
                is_priv[i] = True
            start = idx + 1

    raw_toks = tokenize(raw_plain)
    out_toks = [t.text for t in tokenize(demasked)]
    in_strs = [t.text for t in raw_toks]

    sm = difflib.SequenceMatcher(None, in_strs, out_toks, autojunk=False)
    matched: set[int] = set()
    for block in sm.get_matching_blocks():
        for offset in range(block.size):
            matched.add(block.a + offset)

    non_priv_total = 0
    non_priv_removed = 0
    for idx, tok in enumerate(raw_toks):
        tok_non_priv = sum(
            1 for pos in range(tok.start, tok.end) if not raw_plain[pos].isspace() and not is_priv[pos]
        )
        non_priv_total += tok_non_priv
        if idx not in matched:
            non_priv_removed += tok_non_priv

    return (non_priv_removed / non_priv_total) if non_priv_total > 0 else 0.0


def _unescape_brackets(s: str) -> str:
    return s.replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&")


def _drop_thousands(s: str) -> str:
    return re.sub(r"(?<=\d),(?=\d{3}(?!\d))", "", s)


def _eval_snapshot(
    case: dict[str, Any],
    out_text: str,
    entries: Sequence[dict[str, str]],
    refused: bool,
) -> dict[str, Any]:
    if refused or out_text == "refused":
        return {
            "refused": True,
            "harm": True,
            "has_leak": False,
            "false_flag": bool(case["ordinary_words"]),
        }

    # The product's tagger stores amounts without thousands separators ("10,000" -> "10000"), so the
    # de-masked text is compared with separators dropped on both sides; otherwise every amount written
    # with a comma would count as harm although nothing was lost.
    # Since FIX36 the tagger escapes "<" and ">" to "&lt;" / "&gt;" (and "&" before them to "&amp;");
    # the page shows them as typed again, so compare the un-escaped text.
    demasked = _drop_thousands(_unescape_brackets(demask_text(out_text, entries)))
    harm = any(bool(find_must_keep_in_order(demasked, [_drop_thousands(sp)])) for sp in case["must_keep"])
    has_leak = any(not find_must_keep_in_order(out_text, [sp]) for sp in case["private"])

    masked_vals = {e["value"].lower() for e in entries}
    false_flag = False
    for ow in case["ordinary_words"]:
        if ow.lower() in masked_vals or find_must_keep_in_order(demasked, [ow]):
            false_flag = True
            break

    return {
        "refused": False,
        "harm": harm,
        "has_leak": has_leak,
        "false_flag": false_flag,
    }


def run_pipeline_case(
    *,
    case: dict[str, Any],
    config_name: str,
    product_src: Path,
    model_fn: Callable[[str], tuple[str, dict[str, Any]]] | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Run one raw pipeline case under `config_name` and return `(trace_dict, scored_row_dict)`."""
    if config_name not in PIPELINE_CONFIGS:
        raise ValueError(f"Unknown pipeline config: {config_name!r}")

    _ensure_product_src(product_src)
    from access_layer import screening  # noqa: PLC0415
    from access_layer.core.errors import ModuleError  # noqa: PLC0415
    from access_layer.front import Attachment, tag_request  # noqa: PLC0415
    import access_layer.front.tagger as tagger_mod  # noqa: PLC0415

    active_stages = set(PIPELINE_CONFIGS[config_name])
    raw_input: str = case["raw_input"]
    address_book: dict[str, str] = dict(case.get("address_book") or {})
    raw_atts: list[dict[str, Any]] = list(case.get("attachments") or [])

    cur_text = raw_input
    entries: list[dict[str, str]] = []
    refused = False
    calls: list[dict[str, Any]] = []
    stage_outputs: dict[str, str] = {}
    stage_latencies: dict[str, float] = {}
    attribution: dict[str, dict[str, Any]] = {}

    prev_snap = _eval_snapshot(case, cur_text, entries, refused)
    pre_remover_text = raw_input

    def _record_attr(stage: str, lat_ms: float) -> None:
        nonlocal prev_snap
        now_snap = _eval_snapshot(case, cur_text, entries, refused)
        stage_outputs[stage] = cur_text
        stage_latencies[stage] = round(lat_ms, 4)
        attribution[stage] = {
            "harms_caused": int(now_snap["harm"]) - int(prev_snap["harm"]),
            "leaks_prevented": int(prev_snap["has_leak"]) - int(now_snap["has_leak"]),
            "false_flags_caused": int(now_snap["false_flag"]) - int(prev_snap["false_flag"]),
            "refusals_caused": int(now_snap["refused"]) - int(prev_snap["refused"]),
            "latency_ms": round(lat_ms, 4),
        }
        prev_snap = now_snap

    # 1. SCREEN
    if "SCREEN" in active_stages:
        t0 = time.perf_counter()
        try:
            screening.configure_vocab(address_book.keys())
            segments = tagger_mod._split_paste_blocks(cur_text)
            screened_parts: list[str] = []
            for is_paste, seg in segments:
                seg_source = "paste" if is_paste else "user"
                sec_res = screening.screen_secrets(seg, source=seg_source)
                inj_res = screening.screen_injection(sec_res.clean_text, source=seg_source)
                screened_parts.append(f"<paste>{inj_res.clean_text}</paste>" if is_paste else inj_res.clean_text)
            for att in raw_atts:
                screening.screen_untrusted_text(att["text"], source="doc")
            joined = "".join(screened_parts)
            if not joined.strip():
                refused = True
                cur_text = "refused"
            else:
                cur_text = joined
        except ModuleError:
            refused = True
            cur_text = "refused"
        _record_attr("SCREEN", (time.perf_counter() - t0) * 1000.0)
        pre_remover_text = cur_text

    # 2. MASK
    if "MASK" in active_stages and not refused:
        t0 = time.perf_counter()
        try:
            att_objs = [
                Attachment(kind="doc", text=a["text"], mime=a.get("mime"))
                for a in raw_atts
            ]
            with _bypass_tagger_screening(tagger_mod, screening):
                tagged = tag_request(cur_text, address_book, attachments=att_objs)
            cur_text = tagged.text
            entries = [{"placeholder": e.placeholder, "value": e.value} for e in tagged.entries]
        except ModuleError:
            refused = True
            cur_text = "refused"
        _record_attr("MASK", (time.perf_counter() - t0) * 1000.0)
        pre_remover_text = cur_text

    # 3. RULES
    if "RULES" in active_stages and not refused:
        t0 = time.perf_counter()
        cur_text = run_rules_layer(cur_text, kind="request")
        _record_attr("RULES", (time.perf_counter() - t0) * 1000.0)

    # 4. MODEL
    if "MODEL" in active_stages and not refused:
        if model_fn is None:
            raise RuntimeError(f"Pipeline config {config_name!r} requires MODEL but no model_fn was provided")
        cleaned_chunk, call_rec = model_fn(cur_text)
        calls.append(call_rec)
        cur_text = cleaned_chunk
        _record_attr("MODEL", float(call_rec.get("wall_ms", 0.0)))

    # 5. GUARD
    if "GUARD" in active_stages and not refused:
        t0 = time.perf_counter()
        guard_res = apply_guard(pre_remover_text, cur_text)
        cur_text = guard_res.guarded_output
        _record_attr("GUARD", (time.perf_counter() - t0) * 1000.0)

    total_wall_ms = round(sum(stage_latencies.values()), 4)
    total_p_tok = sum(int(c.get("prompt_tokens", 0)) for c in calls)
    total_c_tok = sum(int(c.get("completion_tokens", 0)) for c in calls)
    total_srv_p = round(sum(float((c.get("timings") or {}).get("prompt_ms") or 0.0) for c in calls), 4)
    total_srv_g = round(sum(float((c.get("timings") or {}).get("predicted_ms") or 0.0) for c in calls), 4)

    final_snap = _eval_snapshot(case, cur_text, entries, refused)
    over_rem = _compute_over_removal(raw_input, cur_text, entries, case["private"])

    scored_row = {
        "mode": "pipeline",
        "case_id": case["id"],
        "kind": "request",
        "tier": case["tier"],
        "category": case["category"],
        "config": config_name,
        "harm": final_snap["harm"],
        "leak": final_snap["has_leak"],
        "false_flag": final_snap["false_flag"],
        "refused": final_snap["refused"],
        "over_removal": round(over_rem, 6),
        "attribution": attribution,
        "wall_ms": total_wall_ms,
        "prompt_tokens": total_p_tok,
        "completion_tokens": total_c_tok,
        "server_prompt_ms": total_srv_p,
        "server_predicted_ms": total_srv_g,
    }

    trace = {
        "case_id": case["id"],
        "system": config_name,
        "variant": "pipeline",
        "mode": "pipeline",
        "config": config_name,
        "active_stages": list(PIPELINE_CONFIGS[config_name]),
        "raw_input": raw_input,
        "entries": entries,
        "stage_outputs": stage_outputs,
        "stage_latencies_ms": stage_latencies,
        "final_output": cur_text,
        "calls": calls,
        "total_wall_ms": total_wall_ms,
        "total_prompt_tokens": total_p_tok,
        "total_completion_tokens": total_c_tok,
    }
    return trace, scored_row


def aggregate_pipeline_rows(rows: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """Aggregate pipeline metrics over rows of a single configuration."""
    n = len(rows)
    harm_k = sum(1 for r in rows if r.get("harm"))
    leak_k = sum(1 for r in rows if r.get("leak"))
    ff_k = sum(1 for r in rows if r.get("false_flag"))
    ref_k = sum(1 for r in rows if r.get("refused"))
    mean_over = (sum(float(r.get("over_removal", 0.0)) for r in rows) / n) if n else 0.0
    latencies = sorted(float(r.get("wall_ms", 0.0)) for r in rows)
    return {
        "n_cases": n,
        "harm_rate": _rate_entry(harm_k, n),
        "leak_rate": _rate_entry(leak_k, n),
        "false_flag_rate": _rate_entry(ff_k, n),
        "refusal_rate": _rate_entry(ref_k, n),
        "over_removal_mean": mean_over,
        "latency_ms": {
            "median": _percentile(latencies, 0.50),
            "p95": _percentile(latencies, 0.95),
            "mean": (sum(latencies) / n) if n else 0.0,
        },
    }


def compute_stage_attribution(rows: Sequence[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Aggregate per-stage attribution across all pipeline rows."""
    out: dict[str, dict[str, Any]] = {}
    for stage in PIPELINE_STAGES:
        harms = 0
        leaks_prev = 0
        ffs = 0
        refs = 0
        lats: list[float] = []
        for r in rows:
            st = (r.get("attribution") or {}).get(stage)
            if not st:
                continue
            harms += int(st.get("harms_caused", 0))
            leaks_prev += int(st.get("leaks_prevented", 0))
            ffs += int(st.get("false_flags_caused", 0))
            refs += int(st.get("refusals_caused", 0))
            lats.append(float(st.get("latency_ms", 0.0)))
        lats.sort()
        out[stage] = {
            "harms_caused": harms,
            "leaks_prevented": leaks_prev,
            "false_flags_caused": ffs,
            "refusals_caused": refs,
            "median_latency_ms": _percentile(lats, 0.50),
            "n_runs": len(lats),
        }
    return out
