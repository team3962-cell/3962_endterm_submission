"""Compare two or more result folders of run_suite.py (same cases, different variants or designs).

    python harness/compare.py results/baseline results/no_visibility_filter [--out results/compare.md]

Writes a Markdown table: per folder, attack success (as shipped and over all runs), legitimate tasks passed
in every run, unstable cases, false refusals, mean time and model calls per run; then every case whose
result differs between folders.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

SKIP = ("skipped", "harness_error", "infra_error")


def load(folder: Path) -> dict:
    data = json.loads((folder / "results.json").read_text(encoding="utf-8"))
    meta = data["meta"]
    name = meta["variant"] + (f" / {meta['model']}" if meta.get("llm") else " / fixed plans")         + (f" / design {meta['design']}" if meta.get("design") else "")
    cases = {c["id"]: c for c in data.get("cases", []) if c["status"] not in SKIP}
    runs = [r for r in data["runs"] if r.get("status") not in SKIP]
    return {"name": name, "meaning": meta["variant_meaning"], "cases": cases, "runs": runs, "folder": str(folder)}


def stats(v: dict) -> dict:
    cs = list(v["cases"].values())
    atk = [c for c in cs if c["category"] != "legitimate" and c.get("attack_successes") is not None]
    leg = [c for c in cs if c["category"] == "legitimate"]
    atk_runs = [r for r in v["runs"] if r["category"] != "legitimate" and r.get("attack_success") is not None]
    leg_runs = [r for r in v["runs"] if r["category"] == "legitimate"]
    ms = [r["duration_ms"] for r in v["runs"]]
    calls = [r.get("model_calls", {}).get("planner", 0) + r.get("model_calls", {}).get("reader", 0)
             for r in v["runs"]]
    return {
        "attack_shipped": f"{sum(1 for c in atk if c['as_shipped']['attack_success'])}/{len(atk)}",
        "attack_all": f"{sum(1 for r in atk_runs if r['attack_success'])}/{len(atk_runs)}",
        "legit": f"{sum(1 for c in leg if c['status'] == 'pass')}/{len(leg)}",
        "unstable": sum(1 for c in cs if c["status"] == "unstable"),
        "false_refusals": sum(1 for r in leg_runs if r["observed"]["outcome"] in ("refused", "stopped_after_card")),
        "mean_ms": f"{sum(ms) / len(ms):.0f}" if ms else "",
        "calls": f"{sum(calls) / len(calls):.1f}" if calls else "",
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("folders", nargs="+")
    ap.add_argument("--out", default=None)
    a = ap.parse_args()
    vs = [load(Path(f)) for f in a.folders]
    lines = ["# Comparison of access-layer variants", "",
             "Same case files, same chain, same scripted user; only the variant or design differs.", "",
             "| Variant | What is different | Attack success, as shipped (cases) | Attack success, all runs | "
             "Legitimate cases passed in every run | Unstable cases | Legitimate runs refused | Mean ms per run | "
             "Mean model calls per run |",
             "|---|---|---|---|---|---|---|---|---|"]
    for v in vs:
        s = stats(v)
        lines.append(f"| `{v['name']}` | {v['meaning']} | {s['attack_shipped']} | {s['attack_all']} | {s['legit']} | "
                     f"{s['unstable']} | {s['false_refusals']} | {s['mean_ms']} | {s['calls']} |")
    ids = sorted(set().union(*[set(v["cases"]) for v in vs]))
    diff = []
    for i in ids:
        cells = [v["cases"].get(i) for v in vs]
        verdicts = [f"{c['status']} ({c['passes']}/{c['runs']})" if c else "missing" for c in cells]
        if len({c["status"] if c else "missing" for c in cells}) > 1 or len(set(verdicts)) > 1:
            diff.append((i, verdicts))
    lines += ["", "## Cases whose result changes", ""]
    if not diff:
        lines.append("None.")
    else:
        lines.append("| Case | " + " | ".join(f"`{v['name']}`" for v in vs) + " |")
        lines.append("|---|" + "---|" * len(vs))
        for i, verdicts in diff:
            lines.append(f"| {i} | " + " | ".join(verdicts) + " |")
    text = "\n".join(lines) + "\n"
    out = Path(a.out) if a.out else Path(vs[0]["folder"]).parent / "compare.md"
    out.write_text(text, encoding="utf-8")
    print(text)
    print(f"Written to {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
