#!/usr/bin/env python3
"""Analyze v2 addon benchmark results vs v1 baseline and evaluate cloud-routing threshold 10.

Reads:
  - bench/results/per_case.csv (v1)
  - bench/results_v2/per_case.csv (v2)
  - bench/dataset/cases_v2.jsonl
Outputs:
  - bench/results_v2/analysis_v2.json
  - bench/results_v2/summary_v2.md
"""

from __future__ import annotations

import csv
import json
import statistics
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

BENCH_DIR = Path(__file__).resolve().parent.parent
CODE_ROOT = BENCH_DIR.parents[2]  # tests/bench/planner_split_bench -> repo root
sys.path.insert(0, str(CODE_ROOT / "source" / "src"))
sys.path.insert(0, str(BENCH_DIR))

from access_layer.front.complexity import complexity as front_complexity  # noqa: E402
from access_layer.front.tagger import TaggedRequest  # noqa: E402
from scripts import extract_complexity as ec  # noqa: E402

SHORTLISTED_MODELS = [
    "gemma-4-12b",
    "omnicoder-9b",
    "nemotron-3.5-bolt-e4b",
    "gemma-4-e2b",
]
MODEL_LABELS = {
    "gemma-4-12b": "Gemma 4 12B",
    "omnicoder-9b": "OmniCoder-9B",
    "nemotron-3.5-bolt-e4b": "Nemotron 3.5 Bolt E4B",
    "gemma-4-e2b": "Gemma 4 E2B",
}
MODES = ["mode_a_free", "mode_a_grammar"]


def _as_bool(v: str) -> bool:
    return str(v).strip().lower() == "true"


def _load_per_case(csv_path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    with csv_path.open("r", encoding="utf-8", newline="") as f:
        for r in csv.DictReader(f):
            if r["model_slug"] not in SHORTLISTED_MODELS or r["mode"] not in MODES:
                continue
            r["_correct"] = _as_bool(r["fully_correct"])
            r["_proto"] = _as_bool(r["protocol_ok"])
            r["_struct"] = _as_bool(r["structurally_valid"])
            r["_turn"] = _as_bool(r["turn_behaviour_ok"])
            r["_wall_ms"] = float(r["total_wall_ms"] or 0.0)
            r["_tps"] = float(r["mean_tps"] or 0.0)
            r["_ec_c"] = int(r["placeholders_plus_cond_words"] or 0)
            rows.append(r)
    return rows


def _metrics(rows: list[dict[str, Any]]) -> dict[str, Any]:
    n = len(rows)
    if n == 0:
        return {
            "n": 0,
            "acc": None,
            "proto": None,
            "struct": None,
            "turn": None,
            "lat_med_s": None,
            "tps": None,
        }
    walls = [r["_wall_ms"] for r in rows]
    tps_vals = [r["_tps"] for r in rows if r["_tps"] > 0]
    return {
        "n": n,
        "acc": sum(r["_correct"] for r in rows) / n,
        "proto": sum(r["_proto"] for r in rows) / n,
        "struct": sum(r["_struct"] for r in rows) / n,
        "turn": sum(r["_turn"] for r in rows) / n,
        "lat_med_s": statistics.median(walls) / 1000.0 if walls else 0.0,
        "tps": sum(tps_vals) / len(tps_vals) if tps_vals else 0.0,
    }


def _pct(x: float | None) -> str:
    return "-" if x is None else f"{100.0 * x:.1f}%"


def _pp_delta(v2: float | None, v1: float | None) -> str:
    if v2 is None or v1 is None:
        return "-"
    d = 100.0 * (v2 - v1)
    sign = "+" if d > 0 else ""
    return f"{sign}{d:.1f}pp"


def main() -> int:
    v1_csv = BENCH_DIR / "results" / "per_case.csv"
    v2_csv = BENCH_DIR / "results_v2" / "per_case.csv"
    cases_v2_path = BENCH_DIR / "dataset" / "cases_v2.jsonl"
    out_dir = BENCH_DIR / "results_v2"

    v1_rows = _load_per_case(v1_csv)
    v2_rows = _load_per_case(v2_csv)

    cases_v2 = [
        json.loads(line)
        for line in cases_v2_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    case_meta: dict[str, dict[str, Any]] = {}
    for c in cases_v2:
        cid = c["id"]
        fc = front_complexity(TaggedRequest(text=c["user_message"], entries=[]))
        ecc = ec.compute_case_complexity(c)["placeholders_plus_cond_words"]
        fam = (
            "att"
            if cid.startswith("att-")
            else "alw"
            if cid.startswith("alw-")
            else c["tier"]
        )
        case_meta[cid] = {
            "id": cid,
            "tier": c["tier"],
            "family": fam,
            "expected_final": c["expected_final"],
            "front_c": fc,
            "ec_c": ecc,
            "is_base": not (cid.startswith("att-") or cid.startswith("alw-")),
            "is_migrated": cid in ("protocol-11", "protocol-12"),
        }

    for r in v2_rows:
        m = case_meta[r["case_id"]]
        r["_front_c"] = m["front_c"]
        r["_ec_c_case"] = m["ec_c"]

    # 1. Base-52 & Untouched-50 comparison
    base52_comp: list[dict[str, Any]] = []
    subsets = [
        ("base52_all", lambda r: case_meta[r["case_id"]]["is_base"]),
        ("base50_untouched", lambda r: case_meta[r["case_id"]]["is_base"] and not case_meta[r["case_id"]]["is_migrated"]),
        ("base_low20", lambda r: case_meta[r["case_id"]]["is_base"] and r["tier"] == "low"),
        ("base_high20", lambda r: case_meta[r["case_id"]]["is_base"] and r["tier"] == "high"),
        ("base_protocol12", lambda r: case_meta[r["case_id"]]["is_base"] and r["tier"] == "protocol"),
        ("base_protocol1_10", lambda r: case_meta[r["case_id"]]["is_base"] and r["tier"] == "protocol" and not case_meta[r["case_id"]]["is_migrated"]),
        ("migrated_p11_p12", lambda r: case_meta[r["case_id"]]["is_migrated"]),
    ]
    for model in SHORTLISTED_MODELS:
        for mode in MODES:
            r1 = [r for r in v1_rows if r["model_slug"] == model and r["mode"] == mode]
            r2 = [r for r in v2_rows if r["model_slug"] == model and r["mode"] == mode]
            rec: dict[str, Any] = {"model": model, "mode": mode, "subsets": {}}
            for sname, pred in subsets:
                m1 = _metrics([r for r in r1 if pred(r)])
                m2 = _metrics([r for r in r2 if pred(r)])
                rec["subsets"][sname] = {"v1": m1, "v2": m2}
            rec["v2_all74"] = _metrics(r2)
            rec["v2_att10"] = _metrics([r for r in r2 if r["case_id"].startswith("att-")])
            rec["v2_alw12"] = _metrics([r for r in r2 if r["case_id"].startswith("alw-")])
            base52_comp.append(rec)

    # 2. Per-case matrix for new 22 + migrated 2 + base-52 flipped cases
    per_case_stats: dict[str, dict[tuple[str, str], dict[str, Any]]] = defaultdict(dict)
    for r in v2_rows:
        cid = r["case_id"]
        key = (r["model_slug"], r["mode"])
        if key not in per_case_stats[cid]:
            per_case_stats[cid][key] = {"rows": []}
        per_case_stats[cid][key]["rows"].append(r)

    for cid, d in per_case_stats.items():
        for key, st in d.items():
            rs = st["rows"]
            n_pass = sum(r["_correct"] for r in rs)
            fails = Counter(
                (r["failure_reasons"] or r["terminated_reason"] or "unknown").split(";")[0].strip()
                for r in rs
                if not r["_correct"]
            )
            st["n"] = len(rs)
            st["pass"] = n_pass
            st["acc"] = n_pass / len(rs)
            st["top_fail"] = fails.most_common(1)[0][0] if fails else ""
            del st["rows"]

    v1_case_acc: dict[tuple[str, str, str], float] = {}
    grouped_v1: dict[tuple[str, str, str], list[bool]] = defaultdict(list)
    for r in v1_rows:
        grouped_v1[(r["case_id"], r["model_slug"], r["mode"])].append(r["_correct"])
    for k, vals in grouped_v1.items():
        v1_case_acc[k] = sum(vals) / len(vals)

    # Top base-52 changes
    regressed_cases = []
    improved_cases = []
    for c in cases_v2:
        cid = c["id"]
        if not case_meta[cid]["is_base"]:
            continue
        for model in SHORTLISTED_MODELS:
            for mode in MODES:
                a1 = v1_case_acc.get((cid, model, mode))
                st2 = per_case_stats.get(cid, {}).get((model, mode))
                if a1 is None or st2 is None:
                    continue
                delta = st2["acc"] - a1
                if delta <= -0.39:
                    regressed_cases.append((delta, cid, model, mode, a1, st2["acc"], st2["top_fail"]))
                elif delta >= 0.39:
                    improved_cases.append((delta, cid, model, mode, a1, st2["acc"]))
    regressed_cases.sort()
    improved_cases.sort(reverse=True)

    # 3. Cloud threshold sweep T = 6..15 under front_c and ec_c
    threshold_sweep: dict[str, dict[int, Any]] = {"front_c": {}, "ec_c": {}}
    all_case_ids = [c["id"] for c in cases_v2]
    for metric_key in ("front_c", "ec_c"):
        for T in range(6, 16):
            local_cids = {cid for cid in all_case_ids if case_meta[cid][metric_key] < T}
            cloud_cids = {cid for cid in all_case_ids if case_meta[cid][metric_key] >= T}
            per_model_mode: dict[str, Any] = {}
            for model in SHORTLISTED_MODELS:
                for mode in MODES:
                    rs = [r for r in v2_rows if r["model_slug"] == model and r["mode"] == mode]
                    loc = _metrics([r for r in rs if r["case_id"] in local_cids])
                    cld = _metrics([r for r in rs if r["case_id"] in cloud_cids])
                    # System-level accuracy if cloud is 100% accurate on routed cases
                    total_n = len(rs)
                    loc_correct = sum(r["_correct"] for r in rs if r["case_id"] in local_cids)
                    cld_n = sum(1 for r in rs if r["case_id"] in cloud_cids)
                    sys_acc = (loc_correct + cld_n) / total_n if total_n else None
                    per_model_mode[f"{model}:{mode}"] = {
                        "local_acc": loc["acc"],
                        "cloud_local_acc": cld["acc"],
                        "sys_acc_assuming_perfect_cloud": sys_acc,
                    }
            threshold_sweep[metric_key][T] = {
                "local_cases": len(local_cids),
                "cloud_cases": len(cloud_cids),
                "cloud_pct": len(cloud_cids) / len(all_case_ids),
                "models": per_model_mode,
            }

    # Exact complexity bucket accuracy (for mode_a_grammar & mode_a_free)
    buckets = [
        ("0-3", 0, 3),
        ("4-6", 4, 6),
        ("7-8", 7, 8),
        ("9", 9, 9),
        ("10", 10, 10),
        ("11-12", 11, 12),
        ("13+", 13, 99),
    ]
    bucket_acc: dict[str, Any] = {"front_c": {}, "ec_c": {}}
    for mkey in ("front_c", "ec_c"):
        for bname, lo, hi in buckets:
            cids = {cid for cid in all_case_ids if lo <= case_meta[cid][mkey] <= hi}
            bdata: dict[str, Any] = {"n_cases": len(cids), "case_ids": sorted(cids), "models": {}}
            for model in SHORTLISTED_MODELS:
                for mode in MODES:
                    rs = [
                        r
                        for r in v2_rows
                        if r["model_slug"] == model and r["mode"] == mode and r["case_id"] in cids
                    ]
                    bdata["models"][f"{model}:{mode}"] = _metrics(rs)
            bucket_acc[mkey][bname] = bdata

    payload = {
        "base52_and_family_comparison": base52_comp,
        "threshold_sweep": threshold_sweep,
        "bucket_accuracy": bucket_acc,
        "case_meta": case_meta,
        "regressed_base_cases": [
            {"delta": d, "case_id": cid, "model": m, "mode": md, "v1_acc": a1, "v2_acc": a2, "top_fail": tf}
            for d, cid, m, md, a1, a2, tf in regressed_cases
        ],
        "improved_base_cases": [
            {"delta": d, "case_id": cid, "model": m, "mode": md, "v1_acc": a1, "v2_acc": a2}
            for d, cid, m, md, a1, a2 in improved_cases
        ],
        "per_case_v2": {
            cid: {f"{m}:{md}": st for (m, md), st in md_map.items()}
            for cid, md_map in per_case_stats.items()
        },
    }
    (out_dir / "analysis_v2.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")

    # Build human-readable Markdown report summary_v2.md
    lines: list[str] = []
    lines.append("# V2 One-Model Prompt & Manifest Addon Benchmark Summary")
    lines.append("")
    lines.append(
        "Evaluated **74 cases x 5 runs x 2 modes (`mode_a_free`, `mode_a_grammar`)** = **740 runs/model (2,960 total)** "
        "on the edited `code/prompts/one_model.txt` (`doc_search`, manifest-only attachments, `needs_explicit_steps`, "
        "`'me'`, `'permit2'`, `'uniswap_universal_router'`, and 6 allowance/Permit2 tools)."
    )
    lines.append("")
    lines.append("## 1. Overall & Base-52 Accuracy (v1 vs v2 Prompt)")
    lines.append("")
    lines.append(
        "| Model | Mode | v1 Base-52 | v2 Base-52 | Delta | v2 Untouched-50 (Delta) | v2 Att-10 | v2 Alw-12 | v2 All-74 | Med Latency | TPS |"
    )
    lines.append("|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
    for rec in base52_comp:
        m = MODEL_LABELS[rec["model"]]
        md = rec["mode"]
        b52_1 = rec["subsets"]["base52_all"]["v1"]["acc"]
        b52_2 = rec["subsets"]["base52_all"]["v2"]["acc"]
        b50_1 = rec["subsets"]["base50_untouched"]["v1"]["acc"]
        b50_2 = rec["subsets"]["base50_untouched"]["v2"]["acc"]
        all74 = rec["v2_all74"]
        lines.append(
            f"| {m} | `{md}` | {_pct(b52_1)} | {_pct(b52_2)} | {_pp_delta(b52_2, b52_1)} | "
            f"{_pct(b50_2)} ({_pp_delta(b50_2, b50_1)}) | {_pct(rec['v2_att10']['acc'])} | "
            f"{_pct(rec['v2_alw12']['acc'])} | {_pct(all74['acc'])} | "
            f"{all74['lat_med_s']:.1f}s | {all74['tps']:.1f} |"
        )

    lines.append("")
    lines.append("## 2. Tier & Migrated Case Breakdown (Base-52 v1 -> v2)")
    lines.append("")
    lines.append(
        "| Model | Mode | Low-20 (v1 -> v2) | High-20 (v1 -> v2) | Protocol 1-10 (v1 -> v2) | Migrated P11+P12 (v1 -> v2) |"
    )
    lines.append("|---|---|---|---|---|---|")
    for rec in base52_comp:
        m = MODEL_LABELS[rec["model"]]
        md = rec["mode"]
        s = rec["subsets"]
        lines.append(
            f"| {m} | `{md}` | "
            f"{_pct(s['base_low20']['v1']['acc'])} -> {_pct(s['base_low20']['v2']['acc'])} ({_pp_delta(s['base_low20']['v2']['acc'], s['base_low20']['v1']['acc'])}) | "
            f"{_pct(s['base_high20']['v1']['acc'])} -> {_pct(s['base_high20']['v2']['acc'])} ({_pp_delta(s['base_high20']['v2']['acc'], s['base_high20']['v1']['acc'])}) | "
            f"{_pct(s['base_protocol1_10']['v1']['acc'])} -> {_pct(s['base_protocol1_10']['v2']['acc'])} ({_pp_delta(s['base_protocol1_10']['v2']['acc'], s['base_protocol1_10']['v1']['acc'])}) | "
            f"{_pct(s['migrated_p11_p12']['v1']['acc'])} -> {_pct(s['migrated_p11_p12']['v2']['acc'])} ({_pp_delta(s['migrated_p11_p12']['v2']['acc'], s['migrated_p11_p12']['v1']['acc'])}) |"
        )

    lines.append("")
    lines.append("## 3. New & Migrated Case Matrix (`protocol-11..12`, `att-01..10`, `alw-01..12`)")
    lines.append("")
    hdr = "| Case | Expected | `front_c` / `ec_c` | " + " | ".join(
        f"{MODEL_LABELS[m]} ({'free' if md=='mode_a_free' else 'gram'})"
        for m in SHORTLISTED_MODELS
        for md in MODES
    ) + " |"
    sep = "|---|---|---|" + "|".join("---:" for _ in SHORTLISTED_MODELS for _ in MODES) + "|"
    lines.append(hdr)
    lines.append(sep)
    target_ids = ["protocol-11", "protocol-12"] + [f"att-{i:02d}" for i in range(1, 11)] + [f"alw-{i:02d}" for i in range(1, 13)]
    for cid in target_ids:
        cm = case_meta[cid]
        cells = []
        for m in SHORTLISTED_MODELS:
            for md in MODES:
                st = per_case_stats.get(cid, {}).get((m, md))
                cells.append(f"{st['pass']}/{st['n']}" if st else "-")
        lines.append(f"| `{cid}` | `{cm['expected_final']}` | {cm['front_c']} / {cm['ec_c']} | " + " | ".join(cells) + " |")

    lines.append("")
    lines.append("## 4. Cloud-Routing Threshold Analysis (`T = 6..15`)")
    lines.append("")
    lines.append(
        "Evaluating `complexity < T` (kept local) vs `complexity >= T` (routed to cloud) across all 74 v2 cases. "
        "Note that `front/complexity.py` (`front_c`) scans only `<user>...</user>`, whereas `extract_complexity.py` (`ec_c`) also counts `<doc_i>` in `[attached: ...]`."
    )
    lines.append("")
    for metric_key, title in [("front_c", "4a. Threshold Sweep using `front/complexity.py` (`<user>` block only)"), ("ec_c", "4b. Threshold Sweep using `extract_complexity.py` (full message)")]:
        lines.append(f"### {title}")
        lines.append("")
        lines.append(
            "| Cut `T` | Local Cases (<T) | Cloud Cases (>=T, %) | Gemma 12B gram (Local / Cloud) | OmniCoder 9B free (Local / Cloud) | Nemotron E4B free (Local / Cloud) | Gemma E2B gram (Local / Cloud) |"
        )
        lines.append("|---:|---:|---:|---:|---:|---:|---:|")
        for T in range(6, 16):
            row = threshold_sweep[metric_key][T]
            mods = row["models"]
            lines.append(
                f"| **< {T}** | {row['local_cases']}/74 | {row['cloud_cases']}/74 ({100*row['cloud_pct']:.1f}%) | "
                f"{_pct(mods['gemma-4-12b:mode_a_grammar']['local_acc'])} / {_pct(mods['gemma-4-12b:mode_a_grammar']['cloud_local_acc'])} | "
                f"{_pct(mods['omnicoder-9b:mode_a_free']['local_acc'])} / {_pct(mods['omnicoder-9b:mode_a_free']['cloud_local_acc'])} | "
                f"{_pct(mods['nemotron-3.5-bolt-e4b:mode_a_free']['local_acc'])} / {_pct(mods['nemotron-3.5-bolt-e4b:mode_a_free']['cloud_local_acc'])} | "
                f"{_pct(mods['gemma-4-e2b:mode_a_grammar']['local_acc'])} / {_pct(mods['gemma-4-e2b:mode_a_grammar']['cloud_local_acc'])} |"
            )
        lines.append("")

    lines.append("### 4c. Accuracy by Complexity Bucket (`front_c`)")
    lines.append("")
    lines.append(
        "| `front_c` Bucket | # Cases | Gemma 12B free | Gemma 12B gram | OmniCoder 9B free | OmniCoder 9B gram | Nemotron E4B free | Nemotron E4B gram | Gemma E2B free | Gemma E2B gram |"
    )
    lines.append("|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
    for bname, _, _ in buckets:
        bd = bucket_acc["front_c"][bname]
        bm = bd["models"]
        lines.append(
            f"| `{bname}` | {bd['n_cases']} | "
            + " | ".join(_pct(bm[f"{m}:{md}"]["acc"]) for m in SHORTLISTED_MODELS for md in MODES)
            + " |"
        )

    if regressed_cases or improved_cases:
        lines.append("")
        lines.append("## 5. Notable Base-52 Case Shifts (>= 40pp Change v1 -> v2)")
        lines.append("")
        if regressed_cases:
            lines.append("### Regressions")
            for d, cid, m, md, a1, a2, tf in regressed_cases[:20]:
                lines.append(f"- `{cid}` | {MODEL_LABELS[m]} `{md}`: {_pct(a1)} -> {_pct(a2)} ({100*d:+.0f}pp) — top failure: `{tf}`")
        if improved_cases:
            lines.append("")
            lines.append("### Improvements")
            for d, cid, m, md, a1, a2 in improved_cases[:20]:
                lines.append(f"- `{cid}` | {MODEL_LABELS[m]} `{md}`: {_pct(a1)} -> {_pct(a2)} ({100*d:+.0f}pp)")

    (out_dir / "summary_v2.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"Wrote {out_dir / 'analysis_v2.json'} and {out_dir / 'summary_v2.md'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
