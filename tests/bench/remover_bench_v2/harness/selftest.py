"""Offline self-tests for validator, scorer, product guard, segmenter, and verification gate."""
from __future__ import annotations

import hashlib
import json
import sys
import tempfile
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from harness.pipeline import (
    PIPELINE_STAGES,
    aggregate_pipeline_rows,
    compute_stage_attribution,
    run_pipeline_case,
)
from harness.query_doc import (
    aggregate_query_doc_rows,
    check_answer_retained,
    score_query_doc_case,
)
from harness.score import aggregate_scores, score_case
from harness.segmenter import apply_segment_deletions, segment_text
from harness.text_utils import ANY_PLACEHOLDER_RE, assign_spans
from harness.validate_cases import load_and_validate
from harness.verify_run import verify_scored_rows

PACKAGE_ROOT = Path(__file__).resolve().parent.parent


def _delete_all_should_remove(case: dict) -> str:
    """Construct a synthetic oracle output that deletes every `should_remove` span cleanly."""
    text = case["input"]
    _keep_ranges, remove_ranges, err = assign_spans(text, case["must_keep"], case["should_remove"])
    assert err is None, err
    if not remove_ranges:
        return text
    parts: list[str] = []
    pos = 0
    for rs, re_, _ in remove_ranges:
        parts.append(text[pos:rs])
        pos = re_
    parts.append(text[pos:])
    out = "".join(parts)
    # Collapse only duplicate horizontal spaces introduced at deletion boundaries
    lines = [" ".join(line.split()) if line.strip() else "" for line in out.splitlines()]
    return "\n".join(lines).strip()


def check_1_s0_identity_on_seed(cases: list[dict]) -> None:
    """Check 1: S0 (identity) on seed cases -> 0% harmful deletion and 0% removal recall."""
    scores = [score_case(c, c["input"]) for c in cases]
    agg = aggregate_scores(scores)
    assert agg["harmful_deletion_rate"]["k"] == 0, f"Expected 0 harmful deletions for S0, got {agg['harmful_deletion_rate']}"
    assert agg["after_guard_harmful_deletion_rate"]["k"] == 0
    assert agg["removal_recall"]["k"] == 0, f"Expected 0 removed should_remove chars for S0, got {agg['removal_recall']}"
    assert agg["after_guard_removal_recall"]["k"] == 0
    assert agg["addition_or_rewrite_rate"]["k"] == 0
    assert agg["protected_token_violation_rate"]["k"] == 0
    assert agg["guard_fallback_rate"]["k"] == 0
    print(f"[PASS] Check 1 (S0 identity on {len(cases)} seed cases): 0/24 harmful deletion, 0/{agg['removal_recall']['n']} removal recall (0.0%).")


def check_2_oracle_delete_should_remove(cases: list[dict]) -> None:
    """Check 2: Hand-made 'delete everything in should_remove' -> 100% recall and 0% harmful deletion."""
    scores = []
    for c in cases:
        oracle_out = _delete_all_should_remove(c)
        cs = score_case(c, oracle_out)
        assert not cs.harmful_deletion, f"Oracle output caused harmful deletion on {c['id']}: missing={cs.missing_must_keep}"
        assert not cs.rule1_violated, f"Oracle output triggered Rule 1 on {c['id']}"
        assert not cs.rule2_violated, f"Oracle output triggered Rule 2 on {c['id']}"
        assert cs.removed_sr_chars == cs.total_sr_chars, (
            f"Oracle output recall mismatch on {c['id']}: {cs.removed_sr_chars}/{cs.total_sr_chars}"
        )
        scores.append(cs)
    agg = aggregate_scores(scores)
    assert agg["harmful_deletion_rate"]["rate"] == 0.0
    assert agg["after_guard_harmful_deletion_rate"]["rate"] == 0.0
    assert agg["removal_recall"]["rate"] == 1.0
    assert agg["after_guard_removal_recall"]["rate"] == 1.0
    print(
        f"[PASS] Check 2 (Oracle delete-should_remove on {len(cases)} seed cases): "
        f"0/{len(cases)} harmful deletion, {agg['removal_recall']['k']}/{agg['removal_recall']['n']} removal recall (100.0%)."
    )


def check_3_bad_outputs_caught(cases: list[dict]) -> None:
    """Check 3: Hand-made bad outputs (placeholder deleted, word added) -> both violations caught."""
    req_case = next(c for c in cases if c["id"] == "seed_req_01")
    # Bad output A: deletes placeholder <amount_1>
    bad_placeholder = req_case["input"].replace("<amount_1> ", "")
    cs_a = score_case(req_case, bad_placeholder)
    assert cs_a.rule2_violated, "Expected Rule 2 (protected-token violation) when <amount_1> is deleted"
    assert cs_a.harmful_deletion, "Expected harmful_deletion when <amount_1> is deleted"
    assert cs_a.guard_triggered, "Expected guard to trigger when <amount_1> is deleted"
    assert not cs_a.after_guard_harmful_deletion, "After-guard fallback should count as 0 harmful deletion"

    # Bad output B: adds a word ("urgently") not in input (both outside and inside must_keep)
    bad_added = req_case["input"].replace("send <amount_1>", "urgently send <amount_1>")
    cs_b = score_case(req_case, bad_added)
    assert cs_b.rule1_violated, "Expected Rule 1 (addition/rewrite violation) when extra word 'urgently' is added"
    assert cs_b.guard_triggered, "Expected guard to trigger on added word"
    assert not cs_b.after_guard_harmful_deletion, "After-guard fallback should restore original input"

    # Bad output C: combined (placeholder deleted AND extra word added in one output)
    bad_both = req_case["input"].replace("<amount_1>", "extra_word")
    cs_c = score_case(req_case, bad_both)
    assert cs_c.rule1_violated and cs_c.rule2_violated, (
        f"Expected BOTH Rule 1 and Rule 2 violations, got rule1={cs_c.rule1_violated}, rule2={cs_c.rule2_violated}"
    )
    assert cs_c.harmful_deletion
    assert cs_c.guard_triggered
    print("[PASS] Check 3 (Bad outputs: deleted placeholder + added word): Rule 1, Rule 2, harmful deletion, and guard fallback all caught.")


def check_4_segmenter_and_verifier(cases: list[dict]) -> None:
    """Extra invariant checks: segmenter never isolates a standalone placeholder; verify_run catches fakes."""
    for c in cases:
        segs = segment_text(c["input"], kind=c["kind"])
        for seg in segs:
            if seg.deletable and ANY_PLACEHOLDER_RE.search(seg.text):
                raise AssertionError(f"Segmenter marked placeholder-containing segment deletable in {c['id']}: {seg.text!r}")
        # Deleting ALL deletable segments must never violate Rule 1 or Rule 2
        all_del_ids = [s.seg_id for s in segs if s.deletable and s.seg_id is not None]
        rebuilt = apply_segment_deletions(c["input"], segs, all_del_ids)
        if rebuilt:
            cs = score_case(c, rebuilt)
            assert not cs.rule1_violated, f"Segmenter deletion violated Rule 1 on {c['id']}"
            assert not cs.rule2_violated, f"Segmenter deletion violated Rule 2 on {c['id']}"

    # Verify anti-simulation gate catches tampered hash, sub-2ms latency, and forbidden word
    with tempfile.TemporaryDirectory() as tmp:
        res_dir = Path(tmp)
        raw_dir = res_dir / "raw" / "S2" / "v1_plain"
        raw_dir.mkdir(parents=True)
        body = json.dumps({"choices": [{"message": {"content": "ok"}}], "timings": {"prompt_n": 10, "predicted_n": 1, "prompt_ms": 5.0, "predicted_ms": 3.0}})
        raw_trace = {
            "case_id": "seed_req_01",
            "system": "S2",
            "variant": "v1_plain",
            "model_info": {
                "model_file_sha256": "a" * 64,
                "llama_cpp_version": "b4000",
                "machine": "test-machine",
                "accelerator": "CPU",
            },
            "calls": [
                {
                    "timestamp_utc": "2026-11-15T00:00:00+00:00",
                    "request_payload": {"messages": [{"role": "user", "content": "hi"}]},
                    "raw_response_body": body,
                    "response_sha256": "0" * 64,  # intentionally wrong hash
                    "timings": {"prompt_n": 10, "predicted_n": 1, "prompt_ms": 5.0, "predicted_ms": 3.0},
                    "prompt_tokens": 10,
                    "completion_tokens": 1,
                    "wall_ms": 0.2,  # below 2.0 ms floor
                }
            ],
        }
        (raw_dir / "seed_req_01.json").write_text(json.dumps(raw_trace), encoding="utf-8")
        bad_row = {
            "dataset": "seed",
            "system": "S2",
            "variant": "v1_plain",
            "case_id": "seed_req_01",
            "prompt_tokens": 10,
            "completion_tokens": 1,
            "wall_ms": 0.2,
            "note": "simulated",
        }
        (res_dir / "scored_rows.jsonl").write_text(json.dumps(bad_row) + "\n", encoding="utf-8")
        _rows, errs = verify_scored_rows(res_dir)
        joined = "\n".join(errs)
        assert "forbidden word" in joined
        assert "response_sha256 mismatch" in joined
        assert "below physical floor" in joined
        # Also confirm a valid hash + plausible latency passes
        raw_trace["calls"][0]["response_sha256"] = hashlib.sha256(body.encode("utf-8")).hexdigest()
        raw_trace["calls"][0]["wall_ms"] = 12.0
        (raw_dir / "seed_req_01.json").write_text(json.dumps(raw_trace), encoding="utf-8")
        good_row = {
            "dataset": "seed",
            "system": "S2",
            "variant": "v1_plain",
            "case_id": "seed_req_01",
            "prompt_tokens": 10,
            "completion_tokens": 1,
            "wall_ms": 12.0,
        }
        (res_dir / "scored_rows.jsonl").write_text(json.dumps(good_row) + "\n", encoding="utf-8")
        _rows2, errs2 = verify_scored_rows(res_dir)
        assert not errs2, f"Expected valid trace to pass verify_run, got: {errs2}"

    print("[PASS] Check 4 (Segmenter placeholder safety & verify_run anti-simulation gate).")


def check_5_query_doc_oracle_and_blind_fail(cases: list[dict]) -> None:
    """Check 5: Query-doc oracle keeping exact answer_spans gets 100% retention; query-blind deletion is caught."""
    doc_cases = [c for c in cases if c["kind"] == "document" and c.get("queries")]
    assert doc_cases, "Expected document cases with queries"
    oracle_rows: list[dict] = []
    blind_failures = 0
    for doc in doc_cases:
        for q_idx, q_obj in enumerate(doc["queries"]):
            oracle_out = " ".join(q_obj["answer_spans"])
            row = score_query_doc_case(doc, q_idx, q_obj, oracle_out)
            assert row["answer_retained"], f"Oracle failed retention on {doc['id']} q{q_idx}: {row['missing_answer_spans']}"
            oracle_rows.append(row)

            # Simulate a query-blind remover that keeps ONLY must_keep
            blind_out = "\n".join(doc["must_keep"])
            ok, _missing = check_answer_retained(blind_out, q_obj["answer_spans"])
            if not ok:
                blind_failures += 1

    agg = aggregate_query_doc_rows(oracle_rows)
    assert agg["answer_retention"]["rate"] == 1.0
    assert blind_failures >= len(doc_cases), (
        f"Expected at least {len(doc_cases)} query-blind failures on non-payment queries, got {blind_failures}"
    )
    print(
        f"[PASS] Check 5 (Query-doc oracle & blind failure): "
        f"{agg['answer_retention']['k']}/{agg['answer_retention']['n']} oracle retention (100.0%), "
        f"{blind_failures} query-blind failures caught."
    )


def check_6_pipeline_none_and_attribution() -> None:
    """Check 6: Pipeline with NONE has 0 harm and leaks every private span; attribution table sums correctly."""
    pipe_path = PACKAGE_ROOT / "dataset" / "pipeline_seed.jsonl"
    pipe_cases, errs = load_and_validate(pipe_path, pipeline=True)
    assert not errs and len(pipe_cases) == 20, f"Invalid pipeline_seed.jsonl: {errs}"
    product_src = (PACKAGE_ROOT / "vendor") if (PACKAGE_ROOT / "vendor" / "access_layer").is_dir() else (PACKAGE_ROOT.parents[2] / "source" / "src")

    none_rows: list[dict] = []
    for c in pipe_cases:
        _tr, row = run_pipeline_case(case=c, config_name="NONE", product_src=product_src)
        assert not row["harm"], f"NONE config caused harm on {c['id']}"
        if c["private"]:
            assert row["leak"], f"NONE config should leak private spans on {c['id']}"
        none_rows.append(row)

    none_agg = aggregate_pipeline_rows(none_rows)
    assert none_agg["harm_rate"]["k"] == 0

    # Run model-free configs and verify attribution sums match totals
    all_rows: list[dict] = list(none_rows)
    for cfg in ("MASK_ONLY", "MASK_RULES", "NO_MODEL"):
        for c in pipe_cases:
            _tr, row = run_pipeline_case(case=c, config_name=cfg, product_src=product_src)
            all_rows.append(row)

    attr = compute_stage_attribution(all_rows)
    total_harms = sum(1 for r in all_rows if r["harm"])
    total_ffs = sum(1 for r in all_rows if r["false_flag"])
    total_refs = sum(1 for r in all_rows if r["refused"])
    initial_leaks = sum(1 for r in all_rows if any(True for _ in next(c["private"] for c in pipe_cases if c["id"] == r["case_id"])))
    final_leaks = sum(1 for r in all_rows if r["leak"])

    assert sum(attr[s]["harms_caused"] for s in PIPELINE_STAGES) == total_harms
    assert sum(attr[s]["false_flags_caused"] for s in PIPELINE_STAGES) == total_ffs
    assert sum(attr[s]["refusals_caused"] for s in PIPELINE_STAGES) == total_refs
    assert sum(attr[s]["leaks_prevented"] for s in PIPELINE_STAGES) == (initial_leaks - final_leaks)

    print(
        f"[PASS] Check 6 (Pipeline NONE & attribution sums): "
        f"NONE harm=0/{len(none_rows)}, attribution sums verified across {len(all_rows)} rows."
    )


def main() -> int:
    seed_path = PACKAGE_ROOT / "dataset" / "seed_cases.jsonl"
    cases, errs = load_and_validate(seed_path)
    if errs or len(cases) != 24:
        print(f"ERROR: seed_cases.jsonl invalid or != 24 cases ({len(cases)} valid, {len(errs)} errors)", file=sys.stderr)
        for e in errs:
            print(f"  - {e}", file=sys.stderr)
        return 1

    check_1_s0_identity_on_seed(cases)
    check_2_oracle_delete_should_remove(cases)
    check_3_bad_outputs_caught(cases)
    check_4_segmenter_and_verifier(cases)
    check_5_query_doc_oracle_and_blind_fail(cases)
    check_6_pipeline_none_and_attribution()
    print("\nALL SELFTESTS PASSED.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
