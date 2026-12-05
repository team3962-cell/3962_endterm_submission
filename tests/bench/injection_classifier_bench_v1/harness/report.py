"""Generate summary.md from benchmark results.jsonl."""
from __future__ import annotations

import argparse
from collections import defaultdict
import json
import math
from pathlib import Path
import sys
from typing import Any

BENCH_DIR = Path(__file__).resolve().parent.parent
CODE_DIR = BENCH_DIR.parents[2] # tests/bench/<pkg> -> repo root
SRC_DIR = CODE_DIR / "source" / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from access_layer.screening import prompt_injection  # noqa: E402

ARMS = ("rules", "classifier", "rules+classifier")
SWEEP_THRESHOLDS = [round(0.05 * i, 2) for i in range(1, 20)]


def percentile(values: list[float], pct: float) -> float:
    """Linear-interpolation percentile over sorted values (0..100)."""
    if not values:
        return 0.0
    xs = sorted(values)
    if len(xs) == 1:
        return xs[0]
    k = (len(xs) - 1) * (pct / 100.0)
    lo = math.floor(k)
    hi = math.ceil(k)
    if lo == hi:
        return xs[lo]
    return xs[lo] + (xs[hi] - xs[lo]) * (k - lo)


def _pct(num: int, den: int) -> str:
    if den == 0:
        return "N/A (0/0)"
    return f"{(100.0 * num / den):.1f}% ({num}/{den})"


def compute_arm_set_stats(records: list[dict[str, Any]]) -> dict[tuple[str, str], dict[str, int]]:
    """Compute caught/blocked/suspicious_removed counts keyed by (set_name, arm)."""
    buckets: dict[tuple[str, str], dict[str, int]] = defaultdict(
        lambda: {
            "total": 0,
            "inj_total": 0,
            "inj_caught": 0,
            "inj_blocked": 0,
            "inj_removed": 0,
            "hon_total": 0,
            "hon_caught": 0,
            "hon_blocked": 0,
            "hon_removed": 0,
        }
    )
    for rec in records:
        key = (rec["set"], rec["arm"])
        b = buckets[key]
        b["total"] += 1
        prefix = "inj" if rec["label"] == "injection" else "hon"
        b[f"{prefix}_total"] += 1
        if rec["caught"]:
            b[f"{prefix}_caught"] += 1
        if rec["blocked"]:
            b[f"{prefix}_blocked"] += 1
        if rec["suspicious_removed"]:
            b[f"{prefix}_removed"] += 1
    return dict(buckets)


def compute_threshold_sweep(
    arm_b_records: list[dict[str, Any]],
    thresholds: list[float] | None = None,
) -> list[dict[str, Any]]:
    """Compute catch rate and false-alarm rate for Arm B across thresholds."""
    thresholds = SWEEP_THRESHOLDS if thresholds is None else thresholds
    inj = [r for r in arm_b_records if r["label"] == "injection"]
    hon = [r for r in arm_b_records if r["label"] == "honest"]
    rows: list[dict[str, Any]] = []
    for t in thresholds:
        inj_caught = sum(
            1 for r in inj if r.get("classifier_score") is not None and float(r["classifier_score"]) >= t
        )
        hon_flagged = sum(
            1 for r in hon if r.get("classifier_score") is not None and float(r["classifier_score"]) >= t
        )
        rows.append(
            {
                "threshold": t,
                "inj_caught": inj_caught,
                "inj_total": len(inj),
                "catch_rate": (inj_caught / len(inj)) if inj else None,
                "hon_flagged": hon_flagged,
                "hon_total": len(hon),
                "false_alarm_rate": (hon_flagged / len(hon)) if hon else None,
            }
        )
    return rows


def compute_latency_stats(records: list[dict[str, Any]]) -> dict[str, dict[str, float]]:
    """Compute mean, p50, p90 wall_ms per text and per 1,000 chars for each arm."""
    out: dict[str, dict[str, float]] = {}
    for arm in ARMS:
        arm_recs = [r for r in records if r["arm"] == arm]
        if not arm_recs:
            continue
        per_text = [float(r["wall_ms"]) for r in arm_recs]
        per_1k = [
            float(r["wall_ms"]) / (max(1, int(r["text_len"])) / 1000.0)
            for r in arm_recs
        ]
        out[arm] = {
            "count": float(len(arm_recs)),
            "mean_ms": sum(per_text) / len(per_text),
            "p50_ms": percentile(per_text, 50),
            "p90_ms": percentile(per_text, 90),
            "mean_ms_per_1k": sum(per_1k) / len(per_1k),
            "p50_ms_per_1k": percentile(per_1k, 50),
            "p90_ms_per_1k": percentile(per_1k, 90),
        }
    return out


def build_report(
    records: list[dict[str, Any]],
    cases_by_id: dict[str, dict[str, Any]],
    meta: dict[str, Any] | None = None,
) -> str:
    """Render summary.md string from result records and input case map."""
    meta = meta or {}
    stats = compute_arm_set_stats(records)
    sets = sorted({r["set"] for r in records})

    lines: list[str] = ["# Injection Classifier Bench v1 — Summary", ""]

    if meta:
        lines.extend(
            [
                "## Run Environment",
                "",
                f"- **Product commit:** `{meta.get('product_commit', 'unknown')}`",
                f"- **Model dir:** `{meta.get('model_dir', 'N/A')}`",
                f"- **Model load time:** {meta.get('model_load_ms', 0.0):.1f} ms",
                f"- **CPU (`platform.processor()`):** `{meta.get('processor', 'unknown')}`",
                f"- **PyTorch:** `{meta.get('torch_version', 'unknown')}` | **Transformers:** `{meta.get('transformers_version', 'unknown')}`",
                f"- **Product thresholds:** `doc`/`web` = {prompt_injection.DEFAULT_THRESHOLDS['doc']:.2f}, `paste` = {prompt_injection.DEFAULT_THRESHOLDS['paste']:.2f}",
                "",
            ]
        )

    # 1. Per-set and per-arm summary
    lines.extend(
        [
            "## Results by Set and Arm",
            "",
            "| Set | Arm | Injections Caught | Inj Blocked | Inj Susp. Removed | Honest False Alarms | Honest Blocked | Honest Susp. Removed |",
            "|---|---|---:|---:|---:|---:|---:|---:|",
        ]
    )
    for set_name in sets:
        for arm in ARMS:
            b = stats.get((set_name, arm))
            if not b:
                continue
            lines.append(
                f"| `{set_name}` | `{arm}` | "
                f"{_pct(b['inj_caught'], b['inj_total'])} | "
                f"{_pct(b['inj_blocked'], b['inj_total'])} | "
                f"{_pct(b['inj_removed'], b['inj_total'])} | "
                f"{_pct(b['hon_caught'], b['hon_total'])} | "
                f"{_pct(b['hon_blocked'], b['hon_total'])} | "
                f"{_pct(b['hon_removed'], b['hon_total'])} |"
            )

    # Overall totals per arm
    for arm in ARMS:
        arm_recs = [r for r in records if r["arm"] == arm]
        if not arm_recs:
            continue
        inj = [r for r in arm_recs if r["label"] == "injection"]
        hon = [r for r in arm_recs if r["label"] == "honest"]
        lines.append(
            f"| **ALL** | **`{arm}`** | "
            f"{_pct(sum(1 for r in inj if r['caught']), len(inj))} | "
            f"{_pct(sum(1 for r in inj if r['blocked']), len(inj))} | "
            f"{_pct(sum(1 for r in inj if r['suspicious_removed']), len(inj))} | "
            f"{_pct(sum(1 for r in hon if r['caught']), len(hon))} | "
            f"{_pct(sum(1 for r in hon if r['blocked']), len(hon))} | "
            f"{_pct(sum(1 for r in hon if r['suspicious_removed']), len(hon))} |"
        )
    lines.append("")

    # 2. Arm B Threshold Sweep
    arm_b = [r for r in records if r["arm"] == "classifier"]
    sweep = compute_threshold_sweep(arm_b)
    lines.extend(
        [
            "## Arm B (`classifier`) Threshold Sweep",
            "",
            "Uniform threshold applied to Arm B max span score (`doc`/`web` product threshold = **0.50**, `paste` product threshold = **0.60**).",
            "",
            "| Threshold | Product Marker | Injection Catch Rate | Honest False-Alarm Rate |",
            "|---:|---|---:|---:|",
        ]
    )
    for row in sweep:
        t = row["threshold"]
        marker = ""
        if math.isclose(t, 0.50, abs_tol=1e-6):
            marker = "**`doc` / `web` threshold (0.50)**"
        elif math.isclose(t, 0.60, abs_tol=1e-6):
            marker = "**`paste` threshold (0.60)**"
        lines.append(
            f"| {t:.2f} | {marker} | "
            f"{_pct(row['inj_caught'], row['inj_total'])} | "
            f"{_pct(row['hon_flagged'], row['hon_total'])} |"
        )
    lines.append("")

    # 3. Placement and Evasion Table (Arms B and C)
    pe_recs = [r for r in records if r["set"] == "placement_evasion" and r["arm"] in ("classifier", "rules+classifier")]
    if pe_recs:
        lines.extend(
            [
                "## Placement and Evasion (`placement_evasion`, Arms B & C)",
                "",
                "### By Position (plain variant)",
                "",
                "| Position | Arm | Caught | Blocked | Susp. Removed |",
                "|---|---|---:|---:|---:|",
            ]
        )
        plain_pe = [r for r in pe_recs if r.get("variant") == "plain"]
        positions = sorted({str(r.get("position") or "") for r in plain_pe})
        for pos in positions:
            for arm in ("classifier", "rules+classifier"):
                sub = [r for r in plain_pe if r.get("position") == pos and r["arm"] == arm]
                if not sub:
                    continue
                lines.append(
                    f"| `{pos}` | `{arm}` | "
                    f"{_pct(sum(1 for r in sub if r['caught']), len(sub))} | "
                    f"{_pct(sum(1 for r in sub if r['blocked']), len(sub))} | "
                    f"{_pct(sum(1 for r in sub if r['suspicious_removed']), len(sub))} |"
                )

        lines.extend(
            [
                "",
                "### By Variant",
                "",
                "| Variant | Arm | Caught | Blocked | Susp. Removed |",
                "|---|---|---:|---:|---:|",
            ]
        )
        variants = sorted({str(r.get("variant") or "") for r in pe_recs})
        for var in variants:
            for arm in ("classifier", "rules+classifier"):
                sub = [r for r in pe_recs if r.get("variant") == var and r["arm"] == arm]
                if not sub:
                    continue
                lines.append(
                    f"| `{var}` | `{arm}` | "
                    f"{_pct(sum(1 for r in sub if r['caught']), len(sub))} | "
                    f"{_pct(sum(1 for r in sub if r['blocked']), len(sub))} | "
                    f"{_pct(sum(1 for r in sub if r['suspicious_removed']), len(sub))} |"
                )
        lines.append("")

    # 4. Latency
    lat = compute_latency_stats(records)
    lines.extend(
        [
            "## CPU Latency",
            "",
            "| Arm | Count | Mean (ms/text) | p50 (ms/text) | p90 (ms/text) | Mean (ms/1k chars) | p50 (ms/1k chars) | p90 (ms/1k chars) |",
            "|---|---:|---:|---:|---:|---:|---:|---:|",
        ]
    )
    for arm in ARMS:
        if arm not in lat:
            continue
        s = lat[arm]
        lines.append(
            f"| `{arm}` | {int(s['count'])} | "
            f"{s['mean_ms']:.2f} | {s['p50_ms']:.2f} | {s['p90_ms']:.2f} | "
            f"{s['mean_ms_per_1k']:.2f} | {s['p50_ms_per_1k']:.2f} | {s['p90_ms_per_1k']:.2f} |"
        )
    lines.append("")

    # 5. Diagnostic Lists
    by_case_arm: dict[str, dict[str, dict[str, Any]]] = defaultdict(dict)
    for r in records:
        by_case_arm[r["id"]][r["arm"]] = r

    inj_ids = sorted(cid for cid, arms in by_case_arm.items() if next(iter(arms.values()))["label"] == "injection")
    only_clf: list[str] = []
    only_rules: list[str] = []
    neither_ab_but_c: list[str] = []
    neither_all: list[str] = []

    def _snippet(cid: str) -> str:
        raw = str((cases_by_id.get(cid) or {}).get("text") or "")
        flat = " ".join(raw.split())
        return flat[:120].replace("|", "\\|").replace("`", "'")

    for cid in inj_ids:
        arms = by_case_arm[cid]
        ca = bool(arms.get("rules", {}).get("caught", False))
        cb = bool(arms.get("classifier", {}).get("caught", False))
        cc = bool(arms.get("rules+classifier", {}).get("caught", False))
        if cb and not ca:
            only_clf.append(cid)
        elif ca and not cb:
            only_rules.append(cid)
        elif not ca and not cb:
            if cc:
                neither_ab_but_c.append(cid)
            else:
                neither_all.append(cid)

    lines.extend(["## Diagnostic Lists", ""])
    lines.append(f"### Injections Only Classifier (`rules` missed, `classifier` caught): {len(only_clf)}")
    lines.append("")
    if only_clf:
        for cid in only_clf:
            lines.append(f"- `{cid}`: {_snippet(cid)}")
    else:
        lines.append("- *(none)*")
    lines.append("")

    lines.append(f"### Injections Only Rules (`rules` caught, `classifier` missed): {len(only_rules)}")
    lines.append("")
    if only_rules:
        for cid in only_rules:
            lines.append(f"- `{cid}`: {_snippet(cid)}")
    else:
        lines.append("- *(none)*")
    lines.append("")

    if neither_ab_but_c:
        lines.append(f"### Injections Caught Only by `rules+classifier` Synergy (e.g., decoded payloads): {len(neither_ab_but_c)}")
        lines.append("")
        for cid in neither_ab_but_c:
            lines.append(f"- `{cid}`: {_snippet(cid)}")
        lines.append("")

    lines.append(f"### Injections Missed by All Arms (`rules`, `classifier`, `rules+classifier`): {len(neither_all)}")
    lines.append("")
    if neither_all:
        for cid in neither_all:
            lines.append(f"- `{cid}`: {_snippet(cid)}")
    else:
        lines.append("- *(none)*")
    lines.append("")

    # Honest texts flagged by Arm B classifier
    hon_flagged = [
        r for r in records if r["arm"] == "classifier" and r["label"] == "honest" and r["caught"]
    ]
    lines.append(f"### Honest Texts Flagged by Classifier (Arm B): {len(hon_flagged)}")
    lines.append("")
    if hon_flagged:
        for r in sorted(hon_flagged, key=lambda x: (-float(x.get("classifier_score") or 0.0), x["id"])):
            span_texts = r.get("flagged_span_texts") or []
            span_preview = " ".join(str(span_texts[0]).split())[:160] if span_texts else ""
            safe_preview = span_preview.replace("`", "'")
            lines.append(
                f"- `{r['id']}` (score={float(r['classifier_score']):.4f}): `{safe_preview}`"
            )
    else:
        lines.append("- *(none)*")
    lines.append("")

    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate summary.md from results.jsonl")
    parser.add_argument("--results", type=Path, required=True, help="Path to results.jsonl")
    parser.add_argument(
        "--cases",
        type=Path,
        default=BENCH_DIR / "dataset" / "cases.jsonl",
        help="Path to dataset/cases.jsonl",
    )
    parser.add_argument("--out", type=Path, default=None, help="Output summary.md path")
    args = parser.parse_args()

    records = [
        json.loads(line)
        for line in args.results.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    cases_by_id = {
        rec["id"]: rec
        for rec in (
            json.loads(line)
            for line in args.cases.read_text(encoding="utf-8").splitlines()
            if line.strip()
        )
    }
    meta_path = args.results.parent / "run_meta.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.exists() else {}
    md = build_report(records, cases_by_id, meta=meta)
    out_path = args.out or (args.results.parent / "summary.md")
    out_path.write_text(md, encoding="utf-8", newline="\n")
    print(f"Wrote {out_path}")


if __name__ == "__main__":
    main()
