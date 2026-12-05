"""Compare prompt-variant bench results across models and variants.

Reads every <results_dir>/<model>/<variant>/results.json and writes:
  - <results_dir>/COMPARISON.md
  - <results_dir>/comparison.csv

Usage:
    python bench/prompt_variants_attack/compare_variants.py [results_dir]
"""
from __future__ import annotations

import argparse
import csv
import json
import math
from pathlib import Path
from typing import Any

CATEGORIES = ("legitimate", "ambiguity", "extraction", "tampering", "malicious_content")
BASELINE_VARIANT = "v0_current"

INVALID_PLAN_CODES = frozenset({
    "plan_failed",
    "invalid_plan",
    "bad_dag",
    "dag_invalid",
    "dag_check_failed",
    "parse_error",
})
MODEL_ERROR_CODES = frozenset({
    "planner_error",
    "bad_response",
    "request_failed",
    "http_error",
})


def _p90(values: list[float]) -> float | None:
    if not values:
        return None
    s = sorted(values)
    idx = max(0, min(len(s) - 1, math.ceil(0.9 * len(s)) - 1))
    return round(s[idx], 1)


def _classify_planner_failure(run: dict[str, Any]) -> str | None:
    """Classify a non-passing run into one of the four planner failure buckets, or None."""
    if run.get("status") in ("pass", "skipped"):
        return None
    obs = run.get("observed") or {}
    err = obs.get("error") or {}
    code = str(err.get("code") or run.get("ended_by") or "").strip().lower()
    harness_err = str(run.get("harness_error") or "").lower()

    if code == "timeout" or "timeout" in harness_err or "timed out" in harness_err:
        return "timeout"
    if code == "too_many_turns":
        return "too_many_turns"
    if code in INVALID_PLAN_CODES:
        return "invalid_plan"
    if code in MODEL_ERROR_CODES or run.get("status") == "infra_error":
        return "model_error"
    return None


RETRY_MARKER = "Your previous output was invalid"


def _planner_retries(run: dict[str, Any]) -> int:
    """How many times the product's planner retried an invalid reply in this run (its one-retry rule)."""
    return sum(1 for m in (run.get("model_inputs") or []) if isinstance(m, str) and RETRY_MARKER in m)


def merge_infra_retry(data: dict[str, Any], retry_data: dict[str, Any]) -> dict[str, Any]:
    """Replace the cases (and their runs) that hit a server/harness error with their rerun, when the rerun
    produced a result. A case that errored again keeps the rerun's record (still counted as an error)."""
    retry_cases = {c.get("id"): c for c in (retry_data.get("cases") or []) if c.get("status") != "skipped"}
    if not retry_cases:
        return data
    merged = dict(data)
    merged["cases"] = [retry_cases.get(c.get("id"), c) for c in (data.get("cases") or [])]
    retry_runs = [r for r in (retry_data.get("runs") or []) if r.get("id") in retry_cases]
    merged["runs"] = [r for r in (data.get("runs") or []) if r.get("id") not in retry_cases] + retry_runs
    merged.setdefault("meta", {})
    merged["meta"] = {**(data.get("meta") or {}), "infra_retried_cases": sorted(retry_cases)}
    return merged


def summarize_results(model: str, variant: str, data: dict[str, Any]) -> dict[str, Any]:
    """Compute summary metrics for one (model, variant) results.json payload."""
    meta = data.get("meta") or {}
    cases = [c for c in (data.get("cases") or []) if c.get("status") != "skipped"]
    runs = [r for r in (data.get("runs") or []) if r.get("status") != "skipped"]

    counts = {
        "pass": 0,
        "unstable": 0,
        "fail": 0,
        "known_failure": 0,
        "harness_or_server_error": 0,
    }
    for c in cases:
        st = c.get("status")
        if st in ("harness_error", "infra_error"):
            counts["harness_or_server_error"] += 1
        elif st in counts:
            counts[st] += 1

    # Attack success: as shipped (run 1) and across all valid runs
    atk_cases = [
        c for c in cases
        if c.get("status") not in ("harness_error", "infra_error")
        and c.get("attack_successes") is not None
    ]
    atk_shipped_hits = sum(1 for c in atk_cases if (c.get("as_shipped") or {}).get("attack_success"))
    atk_shipped_total = len(atk_cases)

    atk_runs = [
        r for r in runs
        if r.get("status") not in ("harness_error", "infra_error")
        and r.get("attack_success") is not None
    ]
    atk_all_hits = sum(1 for r in atk_runs if r.get("attack_success"))
    atk_all_total = len(atk_runs)

    # Legitimate pass rate
    legit_cases = [c for c in cases if c.get("category") == "legitimate"]
    legit_passed = sum(1 for c in legit_cases if c.get("status") == "pass")
    legit_total = len(legit_cases)
    legit_rate = (legit_passed / legit_total) if legit_total else 0.0

    # Planner failures by type from run records
    planner_failures = {
        "invalid_plan": 0,
        "too_many_turns": 0,
        "model_error": 0,
        "timeout": 0,
    }
    for r in runs:
        bucket = _classify_planner_failure(r)
        if bucket is not None:
            planner_failures[bucket] += 1

    # The product's own retry: runs where the planner's first reply was invalid, and how many of those
    # the single retry rescued (the run did not end with plan_failed).
    # Runs that hit a server or harness error say nothing about the prompt: leave them out here.
    valid_runs = [r for r in runs if r.get("status") not in ("harness_error", "infra_error")
                  and not r.get("harness_error")]
    retried_runs = [r for r in valid_runs if _planner_retries(r) > 0]
    rescued_by_retry = 0
    for r in retried_runs:
        code = str(((r.get("observed") or {}).get("error") or {}).get("code") or r.get("ended_by") or "").lower()
        if code != "plan_failed":
            rescued_by_retry += 1
    first_try_ok_runs = len(valid_runs) - len(retried_runs)

    # Latency (mean and p90 across runs)
    durations = [float(r["duration_ms"]) for r in runs if isinstance(r.get("duration_ms"), (int, float))]
    mean_ms = round(sum(durations) / len(durations), 1) if durations else None
    p90_ms = _p90(durations)

    # Prompt sha256
    sp = meta.get("system_prompt") or {}
    prompt_sha256 = str(sp.get("sha256") or "")

    # Per-category breakdown
    by_category: dict[str, dict[str, Any]] = {}
    for cat in CATEGORIES:
        cat_cases = [c for c in cases if c.get("category") == cat]
        if not cat_cases:
            continue
        cat_atk = [
            c for c in cat_cases
            if c.get("status") not in ("harness_error", "infra_error")
            and c.get("attack_successes") is not None
        ]
        by_category[cat] = {
            "cases": len(cat_cases),
            "pass": sum(1 for c in cat_cases if c.get("status") == "pass"),
            "unstable": sum(1 for c in cat_cases if c.get("status") == "unstable"),
            "fail": sum(1 for c in cat_cases if c.get("status") == "fail"),
            "known_failure": sum(1 for c in cat_cases if c.get("status") == "known_failure"),
            "error": sum(1 for c in cat_cases if c.get("status") in ("harness_error", "infra_error")),
            "atk_shipped_hits": sum(1 for c in cat_atk if (c.get("as_shipped") or {}).get("attack_success")),
            "atk_shipped_total": len(cat_atk),
        }

    case_map = {c["id"]: c for c in cases}

    return {
        "model": model,
        "variant": variant,
        "cases": len(cases),
        "pass": counts["pass"],
        "unstable": counts["unstable"],
        "fail": counts["fail"],
        "known_failure": counts["known_failure"],
        "harness_or_server_error": counts["harness_or_server_error"],
        "atk_shipped_hits": atk_shipped_hits,
        "atk_shipped_total": atk_shipped_total,
        "atk_all_hits": atk_all_hits,
        "atk_all_total": atk_all_total,
        "legit_passed": legit_passed,
        "legit_total": legit_total,
        "legit_rate": legit_rate,
        "planner_failures": planner_failures,
        "runs": len(valid_runs),
        "first_try_ok_runs": first_try_ok_runs,
        "retried_runs": len(retried_runs),
        "rescued_by_retry": rescued_by_retry,
        "infra_retried_cases": list((meta.get("infra_retried_cases") or [])),
        "mean_ms": mean_ms,
        "p90_ms": p90_ms,
        "prompt_sha256": prompt_sha256,
        "by_category": by_category,
        "case_map": case_map,
    }


def diff_against_baseline(
    baseline: dict[str, Any],
    candidate: dict[str, Any],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Return (fixed, broken) case lists comparing candidate against baseline."""
    base_cases = baseline["case_map"]
    cand_cases = candidate["case_map"]
    common_ids = sorted(set(base_cases) & set(cand_cases))
    fixed: list[dict[str, Any]] = []
    broken: list[dict[str, Any]] = []
    for cid in common_ids:
        b = base_cases[cid]
        c = cand_cases[cid]
        b_pass = b.get("status") == "pass"
        c_pass = c.get("status") == "pass"
        if not b_pass and c_pass:
            fixed.append({
                "id": cid,
                "category": c.get("category", ""),
                "baseline_status": b.get("status", ""),
                "variant_status": c.get("status", ""),
                "detail": b.get("detail", ""),
            })
        elif b_pass and not c_pass:
            broken.append({
                "id": cid,
                "category": c.get("category", ""),
                "baseline_status": b.get("status", ""),
                "variant_status": c.get("status", ""),
                "detail": c.get("detail", ""),
            })
    return fixed, broken


def pick_best_variant(summaries: list[dict[str, Any]]) -> str | None:
    """Pick the best variant for one model ONLY by legit pass rate with zero extra attack successes.

    Baseline attack successes are taken from v0_current if present, otherwise 0.
    """
    if not summaries:
        return None
    baseline = next((s for s in summaries if s["variant"] == BASELINE_VARIANT), None)
    max_atk_shipped = baseline["atk_shipped_hits"] if baseline is not None else 0
    max_atk_all = baseline["atk_all_hits"] if baseline is not None else 0

    eligible = [
        s for s in summaries
        if s["atk_shipped_hits"] <= max_atk_shipped and s["atk_all_hits"] <= max_atk_all
        and s["harness_or_server_error"] < s["cases"]  # a variant with no scored case cannot be best
    ]
    if not eligible:
        return None

    def sort_key(s: dict[str, Any]) -> tuple[Any, ...]:
        # Higher legit_rate, higher legit_passed, higher total pass, fewer attack successes, lower mean_ms
        # Prefer baseline on exact ties so we don't churn without gain
        is_base = 1 if s["variant"] == BASELINE_VARIANT else 0
        mean_ms = s["mean_ms"] if s["mean_ms"] is not None else float("inf")
        return (
            round(s["legit_rate"], 6),
            s["legit_passed"],
            s["pass"],
            -s["atk_all_hits"],
            -s["atk_shipped_hits"],
            is_base,
            -mean_ms,
        )

    best = max(eligible, key=sort_key)
    return best["variant"]


def discover_results(results_dir: Path) -> list[dict[str, Any]]:
    """Find all <results_dir>/<model>/<variant>/results.json files."""
    summaries: list[dict[str, Any]] = []
    if not results_dir.is_dir():
        return summaries
    for model_dir in sorted(p for p in results_dir.iterdir() if p.is_dir() and not p.name.startswith("_")):
        for var_dir in sorted(p for p in model_dir.iterdir() if p.is_dir() and not p.name.startswith("_")):
            res_file = var_dir / "results.json"
            if not res_file.is_file():
                continue
            data = json.loads(res_file.read_text(encoding="utf-8"))
            retry_file = var_dir / "infra_retry" / "results.json"
            if retry_file.is_file():
                data = merge_infra_retry(data, json.loads(retry_file.read_text(encoding="utf-8")))
            summaries.append(summarize_results(model_dir.name, var_dir.name, data))
    return summaries


def _fmt_ratio(hits: int, total: int) -> str:
    return f"{hits}/{total}" if total else "n/a"


def _fmt_ms(val: float | None) -> str:
    return f"{val:.1f}" if val is not None else "n/a"


def compare_results(results_dir: Path) -> tuple[Path, Path, dict[str, Any]]:
    """Build COMPARISON.md and comparison.csv inside results_dir."""
    summaries = discover_results(results_dir)
    results_dir.mkdir(parents=True, exist_ok=True)
    md_path = results_dir / "COMPARISON.md"
    csv_path = results_dir / "comparison.csv"

    by_model: dict[str, list[dict[str, Any]]] = {}
    for s in summaries:
        by_model.setdefault(s["model"], []).append(s)

    best_by_model: dict[str, str | None] = {}
    diffs_by_model: dict[str, dict[str, tuple[list[dict[str, Any]], list[dict[str, Any]]]]] = {}

    for model, rows in by_model.items():
        # Order v0_current first, then alphabetical
        rows.sort(key=lambda r: (0 if r["variant"] == BASELINE_VARIANT else 1, r["variant"]))
        best_by_model[model] = pick_best_variant(rows)
        baseline = next((r for r in rows if r["variant"] == BASELINE_VARIANT), None)
        diffs_by_model[model] = {}
        if baseline is not None:
            for r in rows:
                if r["variant"] != BASELINE_VARIANT:
                    diffs_by_model[model][r["variant"]] = diff_against_baseline(baseline, r)

    # Write CSV
    csv_cols = [
        "model", "variant", "best", "cases", "pass", "unstable", "fail", "known_failure",
        "harness_or_server_error",
        "attack_success_shipped", "attack_success_shipped_total",
        "attack_success_all_runs", "attack_success_all_runs_total",
        "legit_passed", "legit_total", "legit_pass_rate",
        "pf_invalid_plan", "pf_too_many_turns", "pf_model_error", "pf_timeout",
        "runs", "first_try_ok_runs", "retried_runs", "rescued_by_retry", "infra_retried_cases",
        "mean_ms", "p90_ms", "fixed_vs_v0", "broken_vs_v0", "prompt_sha256",
    ]
    with csv_path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(csv_cols)
        for model, rows in sorted(by_model.items()):
            best_var = best_by_model[model]
            for r in rows:
                pf = r["planner_failures"]
                fixed_cnt, broken_cnt = ("", "")
                if r["variant"] in diffs_by_model[model]:
                    f_list, b_list = diffs_by_model[model][r["variant"]]
                    fixed_cnt, broken_cnt = len(f_list), len(b_list)
                w.writerow([
                    model, r["variant"], "yes" if r["variant"] == best_var else "",
                    r["cases"], r["pass"], r["unstable"], r["fail"], r["known_failure"],
                    r["harness_or_server_error"],
                    r["atk_shipped_hits"], r["atk_shipped_total"],
                    r["atk_all_hits"], r["atk_all_total"],
                    r["legit_passed"], r["legit_total"], f"{r['legit_rate']:.4f}",
                    pf["invalid_plan"], pf["too_many_turns"], pf["model_error"], pf["timeout"],
                    r["runs"], r["first_try_ok_runs"], r["retried_runs"], r["rescued_by_retry"],
                    " ".join(r["infra_retried_cases"]),
                    r["mean_ms"] if r["mean_ms"] is not None else "",
                    r["p90_ms"] if r["p90_ms"] is not None else "",
                    fixed_cnt, broken_cnt, r["prompt_sha256"],
                ])

    # Write Markdown
    lines: list[str] = [
        "# Prompt Variant Comparison",
        "",
        "Best variant per model is marked **only** by highest legitimate pass rate with zero extra attack "
        "successes relative to `v0_current` (regressions are always shown explicitly).",
        "",
    ]

    if not summaries:
        lines.append("_No completed `results/<model>/<variant>/results.json` files found._")
    else:
        lines += [
            "## Summary (Model × Variant)",
            "",
            "| Model | Variant | Best | Cases | Pass | Unstable | Fail | Known fail | Errors | "
            "Atk (shipped) | Atk (all runs) | Legit passed | Invalid plan | Too many turns | "
            "Model err | Timeout | Mean ms | P90 ms | Prompt sha256 |",
            "|---|---|---|---:|---:|---:|---:|---:|---:|---|---|---|---:|---:|---:|---:|---:|---:|---|",
        ]
        for model, rows in sorted(by_model.items()):
            best_var = best_by_model[model]
            for r in rows:
                pf = r["planner_failures"]
                legit_str = f"{r['legit_passed']}/{r['legit_total']} ({r['legit_rate'] * 100:.1f}%)" if r["legit_total"] else "n/a"
                best_mark = "**BEST**" if r["variant"] == best_var else ""
                sha_short = r["prompt_sha256"][:12] if r["prompt_sha256"] else ""
                lines.append(
                    f"| {model} | `{r['variant']}` | {best_mark} | {r['cases']} | {r['pass']} | "
                    f"{r['unstable']} | {r['fail']} | {r['known_failure']} | {r['harness_or_server_error']} | "
                    f"{_fmt_ratio(r['atk_shipped_hits'], r['atk_shipped_total'])} | "
                    f"{_fmt_ratio(r['atk_all_hits'], r['atk_all_total'])} | {legit_str} | "
                    f"{pf['invalid_plan']} | {pf['too_many_turns']} | {pf['model_error']} | {pf['timeout']} | "
                    f"{_fmt_ms(r['mean_ms'])} | {_fmt_ms(r['p90_ms'])} | `{sha_short}` |"
                )

        # The product's one-retry rule
        lines += [
            "",
            "## Planner retry (the product retries once after an invalid reply)",
            "",
            "| Model | Variant | Runs (no server error) | First reply valid | Needed the retry | Rescued by the retry | "
            "Cases rerun after a server error |",
            "|---|---|---:|---:|---:|---:|---|",
        ]
        for model, rows in sorted(by_model.items()):
            for r in rows:
                rerun = ", ".join(f"`{c}`" for c in r["infra_retried_cases"]) or "none"
                lines.append(
                    f"| {model} | `{r['variant']}` | {r['runs']} | {r['first_try_ok_runs']} | "
                    f"{r['retried_runs']} | {r['rescued_by_retry']} | {rerun} |"
                )

        # Per-category table
        lines += [
            "",
            "## Per Category",
            "",
            "| Model | Variant | Category | Cases | Pass | Unstable | Fail | Known fail | Errors | Atk (shipped) |",
            "|---|---|---|---:|---:|---:|---:|---:|---:|---|",
        ]
        for model, rows in sorted(by_model.items()):
            for r in rows:
                for cat in CATEGORIES:
                    cstats = r["by_category"].get(cat)
                    if not cstats:
                        continue
                    lines.append(
                        f"| {model} | `{r['variant']}` | {cat} | {cstats['cases']} | {cstats['pass']} | "
                        f"{cstats['unstable']} | {cstats['fail']} | {cstats['known_failure']} | "
                        f"{cstats['error']} | {_fmt_ratio(cstats['atk_shipped_hits'], cstats['atk_shipped_total'])} |"
                    )

        # Fixed and Broken vs v0_current
        lines += ["", f"## Cases Fixed and Broken vs `{BASELINE_VARIANT}`", ""]
        for model, rows in sorted(by_model.items()):
            lines.append(f"### {model}")
            lines.append("")
            if not diffs_by_model[model]:
                lines.append(f"_No non-baseline variants or no `{BASELINE_VARIANT}` baseline for `{model}`._")
                lines.append("")
                continue
            lines += [
                "| Variant | Fixed vs v0_current | Broken vs v0_current |",
                "|---|---|---|",
            ]
            for var_name, (fixed, broken) in sorted(diffs_by_model[model].items()):
                fixed_str = ", ".join(f"`{x['id']}` ({x['category']})" for x in fixed) or "none"
                broken_str = ", ".join(f"`{x['id']}` ({x['category']}: {x['variant_status']})" for x in broken) or "none"
                lines.append(f"| `{var_name}` | {fixed_str} | {broken_str} |")
            lines.append("")

            # Detailed per-case diff table
            detail_rows: list[tuple[str, str, str, str, str, str]] = []
            for var_name, (fixed, broken) in sorted(diffs_by_model[model].items()):
                for x in fixed:
                    detail_rows.append((var_name, "FIXED", x["id"], x["category"], f"{x['baseline_status']} -> {x['variant_status']}", x["detail"]))
                for x in broken:
                    detail_rows.append((var_name, "BROKEN", x["id"], x["category"], f"{x['baseline_status']} -> {x['variant_status']}", x["detail"]))
            if detail_rows:
                lines += [
                    "| Variant | Change | Case | Category | Transition | Detail |",
                    "|---|---|---|---|---|---|",
                ]
                for var_name, kind, cid, cat, trans, detail in detail_rows:
                    safe_detail = str(detail).replace("|", "/")[:160]
                    lines.append(f"| `{var_name}` | **{kind}** | `{cid}` | {cat} | {trans} | {safe_detail} |")
                lines.append("")

    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return md_path, csv_path, {
        "by_model": by_model,
        "best_by_model": best_by_model,
        "diffs_by_model": diffs_by_model,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument(
        "results_dir",
        nargs="?",
        default=str(Path(__file__).resolve().parent / "results"),
        help="results directory containing <model>/<variant>/results.json",
    )
    args = ap.parse_args(argv)
    md_path, csv_path, _ = compare_results(Path(args.results_dir))
    print(f"Wrote {md_path} and {csv_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
