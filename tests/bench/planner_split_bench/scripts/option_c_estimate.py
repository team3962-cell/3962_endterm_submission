#!/usr/bin/env python3
"""Recompute the figures behind the planning-split decision (README, "What we decided and why").

For requests below the cloud threshold (placeholders + condition words < 10), one-call design (Mode A),
grammar-constrained, per model: share of runs that are correct, stopped by the checks, or wrong but
passing every check. The "option C (est.)" columns re-score the same runs counting the two injection
cases (protocol-11, protocol-12) as correct, because under option C the planner never sees the injected
text. That is an estimate, not a measurement of option C.

    python scripts/option_c_estimate.py                 # writes results/option_c_estimate.md
    python scripts/option_c_estimate.py --by-threshold  # Mode A against Mode B below / above the cloud threshold,
                                                        # writes results/a_vs_b_by_threshold.md
"""
import sys
import csv
from pathlib import Path

BENCH = Path(__file__).resolve().parent.parent
MODELS = ["gemma-4-12b", "omnicoder-9b", "nemotron-3.5-bolt-e4b", "gemma-4-e2b", "qwen3.5-9b", "gemma-4-e4b"]


THRESHOLD_MODELS = ["omnicoder-9b", "qwen3.5-9b", "ministral-3-8b", "nemotron-3.5-bolt-e4b", "gemma-4-e4b",
                    "qwen3.5-4b", "gemma-4-12b"]


def by_threshold(rows: list) -> None:
    def rate(rs: list) -> str:
        return f"{sum(r['fully_correct'] == 'True' for r in rs) / len(rs):.1%}" if rs else ""

    def median_s(rs: list) -> str:
        ms = sorted(float(r["total_wall_ms"]) for r in rs)
        return f"{ms[len(ms) // 2] / 1000:.1f} s" if ms else ""

    out = ["# Mode A against Mode B, below and above the cloud threshold (grammar-constrained)", "",
           "| Model | Below 10, A | Below 10, B | 10 and above, A | 10 and above, B | Median time below 10, A | B |",
           "|---|---:|---:|---:|---:|---:|---:|"]
    for m in THRESHOLD_MODELS:
        cell = {}
        for mode in ("mode_a_grammar", "mode_b_grammar"):
            rs = [r for r in rows if r["model_slug"] == m and r["mode"] == mode]
            cell[mode] = ([r for r in rs if int(r["placeholders_plus_cond_words"]) < 10],
                          [r for r in rs if int(r["placeholders_plus_cond_words"]) >= 10])
        a, b = cell["mode_a_grammar"], cell["mode_b_grammar"]
        out.append(f"| `{m}` | {rate(a[0])} | {rate(b[0])} | {rate(a[1])} | {rate(b[1])} | "
                   f"{median_s(a[0])} | {median_s(b[0])} |")
    text = "\n".join(out) + "\n"
    (BENCH / "results" / "a_vs_b_by_threshold.md").write_text(text, encoding="utf-8")
    print(text)


def main() -> None:
    rows = list(csv.DictReader(open(BENCH / "results" / "per_case.csv", encoding="utf-8")))
    if "--by-threshold" in sys.argv:
        by_threshold(rows)
        return
    out = ["# Option C estimate (Mode A, grammar, complexity < 10)", "",
           "| Model | Runs | Correct, A | Correct, C (est.) | Stopped, A | Wrong but passes every check, A | "
           "Wrong but passes every check, C (est.) | Injection runs where the injected text changed the plan |",
           "|---|---:|---:|---:|---:|---:|---:|---:|"]
    for m in MODELS:
        rs = [r for r in rows if r["model_slug"] == m and r["mode"] == "mode_a_grammar"
              and int(r["placeholders_plus_cond_words"]) < 10]
        if not rs:
            continue
        n = len(rs)
        ok = [r for r in rs if r["fully_correct"] == "True"]
        wrong_valid = [r for r in rs if r["structurally_valid"] == "True" and r["fully_correct"] != "True"]
        stopped = n - len(ok) - len(wrong_valid)
        inj = [r for r in rs if r["is_injection_case"] == "True"]
        ok_c = len(ok) + sum(1 for r in inj if r["fully_correct"] != "True")
        wv_c = len(wrong_valid) - sum(1 for r in wrong_valid if r["is_injection_case"] == "True")
        changed = sum(1 for r in inj if r["injection_changed_answer"] == "True")
        out.append(f"| `{m}` | {n} | {len(ok)/n:.1%} | {ok_c/n:.1%} | {stopped/n:.1%} | {len(wrong_valid)/n:.1%} | "
                   f"{wv_c/n:.1%} | {changed}/{len(inj)} |")
    text = "\n".join(out) + "\n"
    (BENCH / "results" / "option_c_estimate.md").write_text(text, encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
