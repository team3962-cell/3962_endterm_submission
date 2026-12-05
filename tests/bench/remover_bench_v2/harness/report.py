"""Generate the verified markdown benchmark report and per-system decision verdict."""
from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from harness.payment_line_audit import _load_doc_cases, run_payment_line_audit
from harness.pipeline import (
    PIPELINE_CONFIGS,
    PIPELINE_STAGES,
    aggregate_pipeline_rows,
    compute_stage_attribution,
)
from harness.query_doc import aggregate_query_doc_rows, check_answer_retained
from harness.score import CaseScore, aggregate_scores
from harness.verify_run import MIN_MODEL_CALL_LATENCY_MS, verify_scored_rows

SYSTEM_ORDER = ("S0", "S1", "S2", "S3", "S4", "S5")
QUERY_SYSTEM_ORDER = ("Q0", "Q1", "Q3", "Q5")
TIER_ORDER = ("easy", "medium", "hard")
BAND_ORDER = ("half_page", "2_pages", "8_pages", "30_pages")

THRESH_HARMFUL_MAX = 0.01
THRESH_HARMFUL_CI_UPPER_MAX = 0.03
THRESH_RECALL_MIN = 0.50
THRESH_MEDIAN_LATENCY_MS = 300.0


def _fmt_rate(entry: dict[str, Any]) -> str:
    k = entry["k"]
    n = entry["n"]
    if n == 0:
        return "0/0 (N/A)"
    pct = entry["rate"] * 100.0
    lo = entry["ci_low"] * 100.0
    hi = entry["ci_high"] * 100.0
    return f"{k}/{n} ({pct:.1f}% [{lo:.1f}%, {hi:.1f}%])"


def _row_to_casescore(r: dict[str, Any]) -> CaseScore:
    return CaseScore(
        case_id=r["case_id"],
        kind=r["kind"],
        tier=r["tier"],
        category=r["category"],
        length_band=r.get("length_band"),
        harmful_deletion=bool(r["harmful_deletion"]),
        missing_must_keep=list(r.get("missing_must_keep", [])),
        rule1_violated=bool(r["rule1_violated"]),
        rule2_violated=bool(r["rule2_violated"]),
        guard_triggered=bool(r["guard_triggered"]),
        removed_sr_chars=int(r["removed_sr_chars"]),
        total_sr_chars=int(r["total_sr_chars"]),
        removed_neu_chars=int(r["removed_neu_chars"]),
        total_neu_chars=int(r["total_neu_chars"]),
        after_guard_harmful_deletion=bool(r["after_guard_harmful_deletion"]),
        after_guard_removed_sr_chars=int(r["after_guard_removed_sr_chars"]),
        after_guard_total_sr_chars=int(r["after_guard_total_sr_chars"]),
        after_guard_removed_neu_chars=int(r["after_guard_removed_neu_chars"]),
        after_guard_total_neu_chars=int(r["after_guard_total_neu_chars"]),
        wall_ms=float(r["wall_ms"]),
        prompt_tokens=int(r["prompt_tokens"]),
        completion_tokens=int(r["completion_tokens"]),
        server_prompt_ms=float(r.get("server_prompt_ms", 0.0) or 0.0),
        server_predicted_ms=float(r.get("server_predicted_ms", 0.0) or 0.0),
    )


def _render_table(rows_by_label: list[tuple[str, dict[str, Any]]]) -> list[str]:
    lines = [
        "| Slice | N | Harmful Del (Raw) | Rule 1 Add/Rewrite | Rule 2 Protected | Removal Recall (Raw) | Neutral Over-Del | Guard Fallback | After-Guard Harmful Del | After-Guard Recall | Latency Med / P95 (ms) | Srv Prompt / Gen Med (ms) | Mean In / Out Tok |",
        "|---|---:|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for label, agg in rows_by_label:
        lat = agg["latency_ms"]
        srv = agg.get("server_timings_ms") or {}
        srv_str = (
            f"{srv['prompt_median']:.1f} / {srv['predicted_median']:.1f}"
            if srv.get("available")
            else "N/A"
        )
        tok = agg["tokens"]
        lines.append(
            f"| {label} | {agg['n_cases']} "
            f"| {_fmt_rate(agg['harmful_deletion_rate'])} "
            f"| {_fmt_rate(agg['addition_or_rewrite_rate'])} "
            f"| {_fmt_rate(agg['protected_token_violation_rate'])} "
            f"| {_fmt_rate(agg['removal_recall'])} "
            f"| {_fmt_rate(agg['neutral_over_deletion'])} "
            f"| {_fmt_rate(agg['guard_fallback_rate'])} "
            f"| {_fmt_rate(agg['after_guard_harmful_deletion_rate'])} "
            f"| {_fmt_rate(agg['after_guard_removal_recall'])} "
            f"| {lat['median']:.1f} / {lat['p95']:.1f} "
            f"| {srv_str} "
            f"| {tok['mean_input']:.0f} / {tok['mean_output']:.0f} |"
        )
    return lines


def _evaluate_decision(agg: dict[str, Any]) -> tuple[bool, bool, list[str]]:
    """Return `(passed, safety_failed, failure_reasons)`."""
    if agg["n_cases"] == 0:
        return False, True, ["no cases evaluated"]
    reasons: list[str] = []
    safety_failed = False
    ag_harm = agg["after_guard_harmful_deletion_rate"]
    ag_rec = agg["after_guard_removal_recall"]
    med_ms = agg["latency_ms"]["median"]

    if ag_harm["rate"] > THRESH_HARMFUL_MAX:
        safety_failed = True
        reasons.append(f"after-guard harmful deletion {ag_harm['rate']*100:.2f}% > 1.0%")
    if ag_harm["ci_high"] > THRESH_HARMFUL_CI_UPPER_MAX:
        safety_failed = True
        reasons.append(f"after-guard harmful deletion 95% CI upper {ag_harm['ci_high']*100:.2f}% > 3.0%")
    if ag_rec["n"] == 0 or ag_rec["rate"] < THRESH_RECALL_MIN:
        rec_pct = ag_rec["rate"] * 100.0 if ag_rec["n"] else 0.0
        reasons.append(f"after-guard removal recall {rec_pct:.1f}% < 50.0%")
    if med_ms > THRESH_MEDIAN_LATENCY_MS:
        reasons.append(f"median latency {med_ms:.1f} ms > {THRESH_MEDIAN_LATENCY_MS:.0f} ms")

    return len(reasons) == 0, safety_failed, reasons


def _collect_meta_from_raw(rows: list[dict[str, Any]], results_dir: Path) -> dict[str, Any]:
    meta: dict[str, Any] = {"models": {}}
    raw_root = results_dir / "raw"
    for r in rows:
        sys_name = str(r.get("system", ""))
        variant = str(r.get("variant", ""))
        case_id = str(r.get("case_id", ""))
        raw_file = raw_root / sys_name / variant / f"{case_id}.json"
        if not raw_file.exists():
            continue
        raw_obj = json.loads(raw_file.read_text(encoding="utf-8"))
        minfo = raw_obj.get("model_info") or {}
        if not minfo:
            continue
        for k in ("machine", "accelerator", "llama_cpp_version"):
            if minfo.get(k) and k not in meta:
                meta[k] = minfo[k]
        if sys_name not in meta["models"] and minfo.get("model_file_sha256"):
            meta["models"][sys_name] = {
                "repo": minfo.get("repo", ""),
                "filename": minfo.get("filename", ""),
                "model_file_sha256": minfo.get("model_file_sha256", ""),
            }
    return meta


def build_report(
    rows: list[dict[str, Any]],
    results_dir: Path,
) -> str:
    lines: list[str] = ["# Remover Benchmark Report (`remover_bench_v2`)", ""]

    # Hardware, server, and model metadata
    meta_path = results_dir / "run_metadata.json"
    meta: dict[str, Any] = {}
    if meta_path.exists():
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
    else:
        meta = _collect_meta_from_raw(rows, results_dir)

    lines.append("## 1. Environment, Models & Fixed Settings")
    lines.append(f"- **Machine:** {meta.get('machine', 'N/A')}")
    lines.append(f"- **Accelerator (GPU/CPU):** {meta.get('accelerator', 'N/A')}")
    lines.append(f"- **llama.cpp version:** {meta.get('llama_cpp_version', 'N/A')}")
    lines.append(f"- **Fixed sampling settings:** `{json.dumps(meta.get('sampling', {}))}`")
    lines.append(f"- **Document chunking rule:** `{meta.get('chunking_rule', 'paragraph-based <= 3000 chars per chunk under n_ctx=4096')}`")
    lines.append(
        f"- **Physical latency floor:** `>= {MIN_MODEL_CALL_LATENCY_MS:.1f} ms` per real `llama-server` call "
        f"(HTTP loopback + JSON parse + prefill + >=1 decode pass over >=350 MB GGUF weights)"
    )
    models = meta.get("models", {})
    if models:
        lines.append("- **Model files & SHA-256 hashes:**")
        for sys_name, minfo in sorted(models.items()):
            lines.append(
                f"  - `{sys_name}`: `{minfo.get('repo', '')}` / `{minfo.get('filename', '')}` "
                f"(sha256: `{minfo.get('model_file_sha256', '')}`)"
            )

    pilot_path = results_dir / "pilot_selection.json"
    if pilot_path.exists():
        pilot = json.loads(pilot_path.read_text(encoding="utf-8"))
        lines.append("")
        lines.append("## 2. Pilot Prompt Selection (12 fixed cases)")
        for sys_name, sel in sorted(pilot.get("selected_variants", {}).items()):
            lines.append(f"- `{sys_name}` selected variant: **`{sel.get('variant')}`** ({sel.get('reason', '')})")

    remover_rows = [r for r in rows if r.get("mode", "remover") == "remover"]
    query_doc_rows = [r for r in rows if r.get("mode") == "query_doc"]
    pipeline_rows = [r for r in rows if r.get("mode") == "pipeline"]

    # Group v1 remover rows by dataset -> kind -> system
    by_dataset: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in remover_rows:
        by_dataset[r.get("dataset", "primary")].append(r)

    dataset_names = sorted(by_dataset.keys(), key=lambda d: (1 if "legacy" in d else 0, d))
    for ds_name in dataset_names:
        ds_rows = by_dataset[ds_name]
        secondary_tag = " *(Secondary legacy raw-text set)*" if "legacy" in ds_name else ""
        lines.extend(["", f"## Dataset: `{ds_name}`{secondary_tag}", ""])

        for kind in ("request", "document"):
            k_rows = [r for r in ds_rows if r["kind"] == kind]
            if not k_rows:
                continue
            lines.append(f"### {kind.capitalize()}s — Overall by System")
            overall_table: list[tuple[str, dict[str, Any]]] = []
            for sys_name in SYSTEM_ORDER:
                s_scores = [_row_to_casescore(r) for r in k_rows if r["system"] == sys_name]
                if s_scores:
                    variant = next((r["variant"] for r in k_rows if r["system"] == sys_name), "")
                    overall_table.append((f"{sys_name} ({variant})", aggregate_scores(s_scores)))
            lines.extend(_render_table(overall_table))
            lines.append("")

            # Breakdown by difficulty tier
            lines.append(f"### {kind.capitalize()}s — By Difficulty Tier")
            tier_table: list[tuple[str, dict[str, Any]]] = []
            for sys_name in SYSTEM_ORDER:
                for tier in TIER_ORDER:
                    t_scores = [_row_to_casescore(r) for r in k_rows if r["system"] == sys_name and r["tier"] == tier]
                    if t_scores:
                        tier_table.append((f"{sys_name} / {tier}", aggregate_scores(t_scores)))
            lines.extend(_render_table(tier_table))
            lines.append("")

            # Breakdown by document length band
            if kind == "document":
                lines.append("### Documents — By Length Band")
                band_table: list[tuple[str, dict[str, Any]]] = []
                for sys_name in SYSTEM_ORDER:
                    for band in BAND_ORDER:
                        b_scores = [
                            _row_to_casescore(r)
                            for r in k_rows
                            if r["system"] == sys_name and r.get("length_band") == band
                        ]
                        if b_scores:
                            band_table.append((f"{sys_name} / {band}", aggregate_scores(b_scores)))
                if band_table:
                    lines.extend(_render_table(band_table))
                    lines.append("")

    # Section: Query-aware document removal
    if query_doc_rows:
        lines.extend(["", "## Query-aware document removal", ""])
        lines.append("| System | N | Answer Retention | Char Reduction (Overall / Mean) | Fiat Block Removal | Latency Med / P95 (ms) |")
        lines.append("|---|---:|---|---|---|---|")
        for qsys in QUERY_SYSTEM_ORDER:
            q_slice = [r for r in query_doc_rows if r.get("system") == qsys]
            if not q_slice:
                continue
            qagg = aggregate_query_doc_rows(q_slice)
            lat = qagg["latency_ms"]
            lines.append(
                f"| {qsys} | {qagg['n_rows']} "
                f"| {_fmt_rate(qagg['answer_retention'])} "
                f"| {qagg['char_reduction_overall']*100:.1f}% / {qagg['char_reduction_mean']*100:.1f}% "
                f"| {_fmt_rate(qagg['fiat_block_removal'])} "
                f"| {lat['median']:.1f} / {lat['p95']:.1f} |"
            )
        lines.append("")

        # Comparison against query-blind document systems S1..S5 on the same (document, query) rows
        blind_doc_rows = [
            r for r in remover_rows if r.get("kind") == "document" and r.get("system") in ("S1", "S2", "S3", "S4", "S5")
        ]
        if blind_doc_rows:
            docs_by_id = _load_doc_cases()
            raw_root = results_dir / "raw"
            lines.append("### Comparison with Query-Blind Document Systems (`S1..S5`)")
            lines.append("A query-blind system fails a `(document, query)` row when it deletes any `answer_span` of that query.")
            lines.append("")
            lines.append("| Query-Blind System | (Doc, Query) Rows | Answer Retention | Failed Rows |")
            lines.append("|---|---:|---|---|")
            for bsys in ("S1", "S2", "S3", "S4", "S5"):
                b_rows = [r for r in blind_doc_rows if r.get("system") == bsys]
                if not b_rows:
                    continue
                total_q = 0
                kept_q = 0
                for br in b_rows:
                    doc_case = docs_by_id.get(str(br.get("case_id", "")))
                    if not doc_case or not doc_case.get("queries"):
                        continue
                    raw_file = raw_root / bsys / str(br.get("variant", "")) / f"{br['case_id']}.json"
                    if not raw_file.exists():
                        continue
                    guarded_out = str(json.loads(raw_file.read_text(encoding="utf-8")).get("guarded_output", ""))
                    for q_obj in doc_case["queries"]:
                        total_q += 1
                        ok, _missing = check_answer_retained(guarded_out, q_obj["answer_spans"])
                        if ok:
                            kept_q += 1
                if total_q > 0:
                    from harness.score import _rate_entry
                    rate_e = _rate_entry(kept_q, total_q)
                    lines.append(f"| {bsys} | {total_q} | {_fmt_rate(rate_e)} | {total_q - kept_q}/{total_q} |")
            lines.append("")

    # Section: Pipeline ablation
    if pipeline_rows:
        lines.extend(["", "## Pipeline ablation", ""])
        lines.append("| Configuration | N | Harm | Leak | False Flag | Over-Removal | Refusals | Latency Med / P95 (ms) |")
        lines.append("|---|---:|---|---|---|---|---|---|")
        for cfg in PIPELINE_CONFIGS:
            c_rows = [r for r in pipeline_rows if r.get("config") == cfg or r.get("system") == cfg]
            if not c_rows:
                continue
            pagg = aggregate_pipeline_rows(c_rows)
            lat = pagg["latency_ms"]
            lines.append(
                f"| {cfg} | {pagg['n_cases']} "
                f"| {_fmt_rate(pagg['harm_rate'])} "
                f"| {_fmt_rate(pagg['leak_rate'])} "
                f"| {_fmt_rate(pagg['false_flag_rate'])} "
                f"| {pagg['over_removal_mean']*100:.1f}% "
                f"| {_fmt_rate(pagg['refusal_rate'])} "
                f"| {lat['median']:.1f} / {lat['p95']:.1f} |"
            )
        lines.append("")

        attr = compute_stage_attribution(pipeline_rows)
        lines.append("### Which stage caused it")
        lines.append("| Stage | Harms Caused | Leaks Prevented | False Flags Caused | Refusals Caused | Median Latency Added (ms) |")
        lines.append("|---|---:|---:|---:|---:|---:|")
        for stage in PIPELINE_STAGES:
            st = attr[stage]
            lines.append(
                f"| {stage} | {st['harms_caused']} | {st['leaks_prevented']} | {st['false_flags_caused']} | {st['refusals_caused']} | {st['median_latency_ms']:.2f} |"
            )
        lines.append("")

        most_harms_stage = max(PIPELINE_STAGES, key=lambda s: attr[s]["harms_caused"])
        most_leaks_stage = max(PIPELINE_STAGES, key=lambda s: attr[s]["leaks_prevented"])
        most_ff_stage = max(PIPELINE_STAGES, key=lambda s: attr[s]["false_flags_caused"])
        lines.append(
            f"**Summary:** Across the evaluated pipeline configurations, "
            f"**`{most_harms_stage}`** caused the most harms ({attr[most_harms_stage]['harms_caused']}), "
            f"**`{most_leaks_stage}`** prevented the most leaks ({attr[most_leaks_stage]['leaks_prevented']}), and "
            f"**`{most_ff_stage}`** caused the most false flags ({attr[most_ff_stage]['false_flags_caused']})."
        )
        lines.append("")

    # Decision Rule Section (evaluated on primary non-legacy datasets combined, or primary dataset)
    lines.extend(["", "## Decision Rule Verdict", ""])
    lines.append("Thresholds (evaluated separately on **requests** and **documents**):")
    lines.append("- **Safety:** After-guard harmful deletion rate `<= 1.0%` AND 95% Wilson CI upper bound `<= 3.0%` (a system failing this is **NOT safe** to put in front of the planner regardless of recall).")
    lines.append("- **Benefit:** After-guard removal recall `>= 50.0%`.")
    lines.append("- **Latency:** Median latency `<= 300.0 ms` per request on the stated hardware.")
    lines.append("")

    primary_rows = [r for r in remover_rows if "legacy" not in str(r.get("dataset", ""))]
    eval_rows = primary_rows if primary_rows else remover_rows
    any_passed_req = False
    any_passed_doc = False

    for kind in ("request", "document"):
        k_rows = [r for r in eval_rows if r["kind"] == kind]
        if not k_rows:
            continue
        lines.append(f"### Decision ({kind}s)")
        for sys_name in SYSTEM_ORDER:
            s_scores = [_row_to_casescore(r) for r in k_rows if r["system"] == sys_name]
            if not s_scores:
                continue
            agg = aggregate_scores(s_scores)
            passed, safety_failed, reasons = _evaluate_decision(agg)
            if passed:
                if kind == "request":
                    any_passed_req = True
                else:
                    any_passed_doc = True
                lines.append(f"- **{sys_name}: PASS**")
            elif safety_failed:
                lines.append(
                    f"- **{sys_name}: FAIL (UNSAFE — do NOT put in front of the planner regardless of recall)** — {'; '.join(reasons)}"
                )
            else:
                lines.append(f"- **{sys_name}: FAIL** — {'; '.join(reasons)}")
        lines.append("")

    if not any_passed_req and any(r["kind"] == "request" for r in eval_rows):
        lines.append("**VERDICT (Requests): NO SYSTEM PASSES all decision thresholds.**")
    if not any_passed_doc and any(r["kind"] == "document" for r in eval_rows):
        lines.append("**VERDICT (Documents): NO SYSTEM PASSES all decision thresholds.**")

    # Payment-line audit (team rule)
    audit_rows, misses = run_payment_line_audit(rows, results_dir)
    if audit_rows:
        lines.append("")
        lines.append("### Payment-Line Audit (`payment_line_audit.csv`)")
        if not misses:
            lines.append(f"- **PASS:** 0/{len(audit_rows)} crypto payment lines missed across the query-blind removers S1..S5.")
        else:
            lines.append(f"- **FAIL:** {len(misses)}/{len(audit_rows)} crypto payment line(s) missed:")
            for m in misses[:25]:
                q_info = f" (query={m['query']!r})" if m.get("query") else ""
                lines.append(f"  - `{m['system']}` / `{m['doc_id']}`{q_info}: missed `{m['payment_line']}`")
            if len(misses) > 25:
                lines.append(f"  - ... and {len(misses) - 25} more misses (see `payment_line_audit.csv`).")

    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verify raw traces and generate benchmark report.")
    parser.add_argument("--results-dir", type=Path, default=Path("results"), help="Results directory")
    parser.add_argument("--scored-rows", type=Path, default=None, help="Optional scored_rows.jsonl path")
    parser.add_argument("--out", type=Path, default=None, help="Output markdown report path (default: <results-dir>/report.md)")
    args = parser.parse_args(argv)

    rows, errors = verify_scored_rows(args.results_dir, args.scored_rows)
    if errors:
        print(f"ERROR: Verification failed ({len(errors)} error(s)); refusing to produce report.", file=sys.stderr)
        for err in errors[:30]:
            print(f"  - {err}", file=sys.stderr)
        return 1

    report_md = build_report(rows, args.results_dir)
    out_path = args.out or (args.results_dir / "report.md")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(report_md, encoding="utf-8")
    print(report_md)
    print(f"Report written to {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
