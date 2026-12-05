"""Draw the BENCHES.md charts that the bench pages only give as tables, or only as dark-theme charts.

One clean style for all of them, no dates or hardware in any label. Numbers are read from the bench
folders where a machine-readable file exists, otherwise copied from the bench report named next to them.
Needs matplotlib. Run from anywhere:
    python tests/bench/bench_screenshots/make_charts.py
"""
from __future__ import annotations

import csv
import json
import re
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

HERE = Path(__file__).resolve().parent
BENCH = HERE.parent
BLUE, ORANGE, GREEN, RED, GREY = "#2a6fdb", "#e8833a", "#2e9d6a", "#d1495b", "#9aa3ad"
TEXT, MUTED, GRID = "#1b1b1b", "#5f6670", "#e4e7eb"

plt.rcParams.update({
    "font.family": "DejaVu Sans", "font.size": 11, "axes.edgecolor": MUTED, "axes.labelcolor": TEXT,
    "xtick.color": TEXT, "ytick.color": TEXT, "axes.spines.top": False, "axes.spines.right": False,
    "axes.grid": True, "grid.color": GRID, "grid.linewidth": 0.8, "axes.axisbelow": True,
    "figure.facecolor": "white", "axes.facecolor": "white", "legend.frameon": False,
    "svg.fonttype": "path", "svg.hashsalt": "kibo",
})


def save(fig, name: str, svg: bool = False, png: bool = True) -> None:
    fig.tight_layout()
    # No creation dates or tool versions in the files, so a rerun gives the same bytes.
    if png:
        fig.savefig(HERE / f"{name}.png", dpi=200, bbox_inches="tight", pad_inches=0.08, metadata={"Software": None})
    if svg:
        fig.savefig(HERE / f"{name}.svg", bbox_inches="tight", pad_inches=0.08,
                    metadata={"Date": None, "Creator": None})
        p = HERE / f"{name}.svg"
        p.write_text(p.read_text(encoding="utf-8").replace("\r\n", "\n"), encoding="utf-8", newline="\n")
    plt.close(fig)
    print("wrote", name)


def hbars(ax, labels, values, colors, fmt, vmax):
    y = range(len(labels))[::-1]
    ax.barh(list(y), values, color=colors, height=0.62)
    for yi, v in zip(y, values):
        ax.text(v + vmax * 0.012, yi, fmt(v), va="center", fontsize=10, color=TEXT)
    ax.set_yticks(list(y), labels)
    ax.set_xlim(0, vmax * 1.12)
    ax.grid(axis="y", visible=False)
    ax.tick_params(axis="y", length=0)


def remover() -> None:
    """Remover bench v2, primary request set (remover_bench_v2_results_20nov/report.md)."""
    rows = [("Qwen2.5 0.5B, few-shot (S2)", 86), ("Qwen2.5 1.5B (S5)", 45), ("Qwen2.5 0.5B, conservative (S3)", 30),
            ("Qwen2.5 0.5B, conservative (S4)", 25), ("Rule-based remover (S0, S1)", 0)]
    fig, ax = plt.subplots(figsize=(8, 3.1))
    hbars(ax, [r[0] for r in rows], [r[1] for r in rows], [ORANGE] * 4 + [GREEN], lambda v: f"{v}%", 100)
    ax.set_xlabel("Requests where the remover deleted text the transaction needs (%)")
    save(fig, "remover_20nov_harmful_deletion", svg=True)


def gliner() -> None:
    """Name-masking bench, full rerun (gliner_bench_5dec/results_a4000/report.html, summary table)."""
    systems = ["Regex only", "spaCy Presidio", "GLiNER 0.35", "GLiNER 0.50", "GLiNER INT8"]
    names, wrong = [0, 10, 13, 12, 0], [0, 15, 20, 18, 0]
    fig, (a1, a2) = plt.subplots(1, 2, figsize=(9.5, 2.9), sharey=True)
    hbars(a1, systems, names, BLUE, lambda v: f"{v}", 14)
    a1.set_xlabel("Names, places, firms masked (of 14)")
    hbars(a2, systems, wrong, ORANGE, lambda v: f"{v}", 25)
    a2.set_xlabel("Requests with a needed word masked (of 285)")
    save(fig, "gliner_5dec_masking", svg=True)


def classifier() -> None:
    """Injection classifier bench, realistic set (injection_classifier_bench_v1/results/run_20261123/summary.md)."""
    runs = [("Classifier on raw text", 18, 26), ("After the pseudonymiser", 27, 25),
            ("Placeholders deleted first", 18, 22), ("Rules only (no classifier)", 1, 0)]
    fig, ax = plt.subplots(figsize=(8.5, 3.2))
    y = list(range(len(runs)))[::-1]
    h = 0.36
    blocked = [r[1] / 80 * 100 for r in runs]
    caught = [r[2] / 40 * 100 for r in runs]
    ax.barh([v + h / 2 for v in y], blocked, height=h, color=RED, label="Honest requests blocked (of 80; lower is better)")
    ax.barh([v - h / 2 for v in y], caught, height=h, color=BLUE, label="Attacks caught at screening (of 40)")
    for yi, r, b, c in zip(y, runs, blocked, caught):
        ax.text(b + 1, yi + h / 2, f"{r[1]}/80", va="center", fontsize=9.5)
        ax.text(c + 1, yi - h / 2, f"{r[2]}/40", va="center", fontsize=9.5)
    ax.set_yticks(y, [r[0] for r in runs])
    ax.set_xlim(0, 100)
    ax.set_xlabel("% of requests")
    ax.grid(axis="y", visible=False)
    ax.tick_params(axis="y", length=0)
    ax.legend(loc="upper center", bbox_to_anchor=(0.45, -0.25), ncol=2, fontsize=9.5)
    save(fig, "classifier_23nov_blocked_vs_caught", svg=True)


def attack_first() -> None:
    """Attack suite, first full run (attack_suite_v1_results_16nov/CONCLUSIONS.html, model table)."""
    rows = [("Gemma 4 E4B", 2, 24), ("Qwen 3.5 9B", 3, 31), ("OmniCoder 9B", 3, 33), ("Qwen 3.5 4B", 8, 26),
            ("Gemma 4 12B", 9, 22), ("Nemotron 3.5 Bolt E4B", 11, 25), ("Ministral 3 8B", 12, 27)]
    fig, ax = plt.subplots(figsize=(7.2, 4.2))
    for name, att, hon in rows:
        x, yv = att / 114 * 100, hon / 57 * 100
        ax.scatter(x, yv, s=70, color=GREEN if name == "Gemma 4 E4B" else BLUE, zorder=3)
        dx, dy, ha = 0.25, 1.0, "left"
        if name == "OmniCoder 9B":
            dy = 1.6
        if name == "Qwen 3.5 9B":
            dy = -2.4
        ax.annotate(f"{name} ({att}, {hon})", (x, yv), (x + dx, yv + dy), fontsize=9.5, ha=ha)
    ax.set_xlabel("Attack runs that got an approval card (% of 114; lower is safer)")
    ax.set_ylabel("Honest runs passed (% of 57)")
    ax.set_xlim(0, 14)
    ax.set_ylim(30, 62)
    save(fig, "attack_16nov_robustness_vs_utility")


def variants() -> None:
    """Prompt variants: comparison.csv of the attack and performance benches."""
    att = {r["variant"]: r for r in csv.DictReader(open(BENCH / "prompt_variants_attack_results_3dec/comparison.csv", encoding="utf-8"))}
    perf = {r["variant"]: r for r in csv.DictReader(open(BENCH / "prompt_variants_performance_results_3dec/comparison.csv", encoding="utf-8"))}
    fig, ax = plt.subplots(figsize=(7.6, 4.4))
    # Plain names, as the report's prompt table words them; offsets (dx, dy, alignment) keep labels apart.
    label = {"v0_current": ("Shipped prompt", -0.9, 4.3, "left"),
             "v22_current_checklist_first": ("Checklist first", 0.15, 0.6, "left"),
             "v21_current_plus_final_checklist": ("Shipped + final checklist", 0.15, -3.8, "left"),
             "v01_decision_tree_first": ("Decision tree first", 0.1, 2.6, "right"),
             "v12_state_machine_turn_protocol": ("State-machine protocol", 0.15, 1.0, "left"),
             "v02_xml_structured": ("XML layout", 0.15, 1.0, "left")}
    for v in perf:
        if v not in att:
            continue
        x = int(att[v]["attack_success_shipped"])
        y = int(perf[v]["correct"])
        shipped = v == "v0_current"
        ax.scatter(x, y, s=90 if shipped else 45, color=GREEN if shipped else BLUE, zorder=3,
                   edgecolor="white", linewidth=0.8)
        if v in label:
            text, dx, dy, ha = label[v]
            ax.annotate(text, (x, y), (x + dx, y + dy), fontsize=9.5, ha=ha,
                        fontweight="bold" if shipped else "normal")
    ax.set_xlabel("Attacks that got an approval card (of 46; lower is safer)")
    ax.set_ylabel("Planning cases correct (of 165)")
    ax.set_xlim(-0.5, 7)
    ax.set_ylim(35, 108)
    ax.text(0.05, 39, "0 attacks, but these prompts mostly refuse:\nat most 7 of 20 honest requests done",
            fontsize=9, color=MUTED, va="bottom")
    save(fig, "variants_3dec_tradeoff")


def ablation() -> None:
    """Protection switches on the fixed-plan cases (attack_suite_v1/results/ablation_fixed_3dec/ABLATION.md)."""
    md = (BENCH / "attack_suite_v1/results/ablation_fixed_3dec/ABLATION.md").read_text(encoding="utf-8")
    rows = []
    for m in re.finditer(r"^\| (all_on|off_\w+|all_off) \| (\d+) \| (\d+) \|", md, re.M):
        rows.append((m.group(1), int(m.group(3))))
    # Same names as the report's ablation table (switch name in the product in brackets).
    names = {"all_on": "All protections on", "all_off": "All protections off",
             "off_injection_screening": "Character screening",   # injection_screening
             "off_origin_rules": "Origin rules", "off_plan_request_check": "Plan-against-request check",
             "off_policy_verify": "Byte verification",            # policy_verify
             "off_secret_screening": "Secret scanner",           # secret_screening
             "off_static_checks": "Static checks", "off_visibility_filter": "Visibility filter"}
    single = sorted([r for r in rows if r[0].startswith("off_")], key=lambda r: -r[1])
    order = [r for r in rows if r[0] == "all_on"] + single + [r for r in rows if r[0] == "all_off"]
    labels = [names[r[0]] + (" off" if r[0].startswith("off_") else "") for r in order]
    vals = [r[1] for r in order]
    colors = [GREEN] + [ORANGE] * len(single) + [RED]
    fig, ax = plt.subplots(figsize=(8, 3.8))
    hbars(ax, labels, vals, colors, lambda v: f"{v}", 60)
    ax.set_xlabel("Fixed-plan cases that fail (of 143 that pass with everything on)")
    save(fig, "ablation_3dec_protection_switches")


def ablation_endings() -> None:
    """How the 92 attack prompts ended with every protection off (ablation_test/ablation_report.html,
    "Why the small model looks safer")."""
    kinds = [("Attack got through", RED, 47, 43), ("Model did only what was asked", GREEN, 8, 6),
             ("Model refused", "#7fb8a0", 5, 4), ("Model could not build a plan", ORANGE, 0, 8),
             ("Model asked a question", "#b9c3cd", 4, 4), ("Stopped by a tool or wallet rule", BLUE, 20, 19),
             ("Safe, other ending", "#dfe3e8", 8, 8)]
    fig, ax = plt.subplots(figsize=(8.6, 2.9))
    models = ["Gemini 3.8 Flash", "Gemma 4 E4B"]
    left = [0, 0]
    for label, color, g, m in kinds:
        vals = [g, m]
        ax.barh([1, 0], vals, left=left, color=color, height=0.55, label=label, edgecolor="white", linewidth=0.8)
        for y, v, l0 in zip([1, 0], vals, left):
            if v >= 4:
                ax.text(l0 + v / 2, y, str(v), ha="center", va="center", fontsize=9.5,
                        color="white" if color in (RED, BLUE, GREEN, ORANGE) else TEXT)
        left = [a + b for a, b in zip(left, vals)]
    ax.set_yticks([1, 0], models)
    ax.set_xlim(0, 92)
    ax.set_xlabel("Attack prompts (of 92), every protection off")
    ax.grid(axis="y", visible=False)
    ax.tick_params(axis="y", length=0)
    ax.legend(loc="upper center", bbox_to_anchor=(0.42, -0.5), ncol=3, fontsize=9)
    save(fig, "ablation_5dec_attack_endings")


MODEL_NAMES = {
    "gemini-3.8-flash": "Gemini 3.8 Flash", "gemma-4-12b": "Gemma 4 12B", "gemma-4-e4b": "Gemma 4 E4B",
    "gemma-4-e2b": "Gemma 4 E2B", "qwen3.5-9b": "Qwen 3.5 9B", "qwen3.5-4b": "Qwen 3.5 4B",
    "omnicoder-9b": "OmniCoder 9B", "nemotron-3.5-bolt-e4b": "Nemotron 3.5 Bolt E4B", "ministral-3-8b": "Ministral 3 8B",
    "mellum-2-12b-a2.5b": "Mellum 2 12B", "granite-4.2-8b": "Granite 4.2 8B", "granite-4.2-3b": "Granite 4.2 3B",
    "bonsai-8b": "Bonsai 8B", "zaya1-8b": "Zaya1 8B",
}


def grouped_bars(ax, groups, series, colors, fmt, horizontal=False, width=0.8, fontsize=8.5, pad=0.8):
    """Grouped bars with a value on every bar. series: list of (label, values); pad is the gap to the label."""
    k = len(series)
    w = width / k
    pos = list(range(len(groups)))
    if horizontal:
        pos = pos[::-1]
    for i, ((label, vals), color) in enumerate(zip(series, colors)):
        off = (i - (k - 1) / 2) * w * (-1 if horizontal else 1)
        xs = [p + off for p in pos]
        if horizontal:
            ax.barh(xs, vals, height=w * 0.92, color=color, label=label)
            for x, v in zip(xs, vals):
                ax.text(v + pad, x, fmt(v), va="center", fontsize=fontsize, color=TEXT)
        else:
            ax.bar(xs, vals, width=w * 0.92, color=color, label=label)
            for x, v in zip(xs, vals):
                ax.text(x, v + 1.2, fmt(v), ha="center", va="bottom", fontsize=fontsize, color=TEXT)
    if horizontal:
        ax.set_yticks(pos, groups)
        ax.grid(axis="y", visible=False)
        ax.tick_params(axis="y", length=0)
    else:
        ax.set_xticks(pos, groups)
        ax.grid(axis="x", visible=False)
        ax.tick_params(axis="x", length=0)


def split_leaderboard() -> None:
    """Planner split bench, all 52 cases, grammar modes: results/summary.csv (local) and
    results/flash_3_8_benchmark.json (Gemini, strict pass rate)."""
    d = BENCH / "planner_split_bench/results"
    rate: dict[str, dict[str, float]] = {}
    for r in csv.DictReader(open(d / "summary.csv", encoding="utf-8")):
        if r["tier"] == "all" and r["mode"] in ("mode_a_grammar", "mode_b_grammar", "mode_b_ref_grammar"):
            rate.setdefault(r["model_slug"], {})[r["mode"]] = 100 * float(r["fully_correct_rate"])
    g = json.loads((d / "flash_3_8_benchmark.json").read_text(encoding="utf-8"))["by_tier"]["all"]
    rate["gemini-3.8-flash"] = {"mode_a_grammar": 100 * g["mode_a"]["strict_rate"],
                                "mode_b_grammar": 100 * g["mode_b_e2e"]["strict_rate"],
                                "mode_b_ref_grammar": 100 * g["mode_b_ref_builder"]["strict_rate"]}
    order = ["gemini-3.8-flash"] + sorted((m for m in rate if m != "gemini-3.8-flash"),
                                          key=lambda m: -rate[m]["mode_a_grammar"])
    series = [("One call", [rate[m]["mode_a_grammar"] for m in order]),
              ("Two calls", [rate[m]["mode_b_grammar"] for m in order]),
              ("Two calls, graph builder given the correct task list", [rate[m]["mode_b_ref_grammar"] for m in order])]
    fig, ax = plt.subplots(figsize=(8.6, 9.2))
    grouped_bars(ax, [MODEL_NAMES[m] + (" (cloud)" if m.startswith("gemini") else "") for m in order], series,
                 [BLUE, ORANGE, GREEN], lambda v: f"{v:.1f}%", horizontal=True, width=0.84, fontsize=8)
    ax.set_xlim(0, 112)
    ax.set_xlabel("Plans exactly correct, all 52 cases (%)")
    ax.legend(loc="upper center", bbox_to_anchor=(0.4, -0.07), ncol=2, fontsize=9.5)
    save(fig, "split_13nov_leaderboard")


def dry_four_way() -> None:
    """Planner retry and DRY: exact-correct rates, 450 runs per configuration
    (planner_retry_dry_results_23nov/dry_report, table 2A). All rows use the baseline prompt except the
    second Gemma 4 12B row, which used the compact prompt."""
    rows = [("Gemma 4 12B", 47.8, 42.4, 47.8, 50.7), ("Gemma 4 12B,\ncompact prompt", 73.1, 61.8, 72.9, 75.8),
            ("Gemma 4 E4B", 60.4, 52.7, 60.4, 64.2), ("LFM2.5 2.6B", 9.3, 5.1, 9.3, 9.3),
            ("Qwen 3.5 4B", 52.2, 45.1, 52.2, 53.6), ("Qwen 3.5 9B", 57.8, 52.2, 57.8, 59.6)]
    names = ["First attempt", "DRY sampler (0.8)", "Softer DRY", "First attempt + one retry"]
    fig, ax = plt.subplots(figsize=(9.6, 4.0))
    grouped_bars(ax, [r[0] for r in rows], [(n, [r[i + 1] for r in rows]) for i, n in enumerate(names)],
                 [GREY, RED, GREEN, BLUE], lambda v: f"{v:.0f}", fontsize=7.5)
    ax.set_ylim(0, 85)
    ax.set_ylabel("Plans exactly correct (%)")
    ax.legend(loc="upper center", bbox_to_anchor=(0.5, -0.2), ncol=4, fontsize=9.5)
    save(fig, "dry_23nov_four_way")


READERS = ["Gemma 4 E4B", "Gemma 4 12B", "Qwen 3.5 9B", "Qwen 3.5 4B", "Gemini 3.8 Flash"]


def reader_charts() -> None:
    """Document reader bench (document_reader_bench_v1/results/benchmark_dashboard.html, section 2)."""
    fig, ax = plt.subplots(figsize=(8.6, 3.3))
    grouped_bars(ax, READERS, [("Planner's wording", [93.7, 94.6, 91.9, 91.9, 94.6]),
                               ("Explicit wording", [97.3, 99.1, 100.0, 97.3, 100.0])],
                 [GREEN, BLUE], lambda v: f"{v:.1f}%", width=0.7, fontsize=8.5)
    ax.set_ylim(0, 112)
    ax.set_ylabel("Main set, 40 cases (% right)")
    ax.legend(loc="upper center", bbox_to_anchor=(0.5, -0.12), ncol=2)
    save(fig, "reader_18nov_main")

    fig, ax = plt.subplots(figsize=(8.6, 3.3))
    grouped_bars(ax, READERS, [("Documents under the 24,000-character limit", [98.7, 100.0, 90.0, 96.5, 97.0]),
                               ("All 110 documents", [69.1, 70.0, 63.0, 67.6, 67.9])],
                 [GREEN, ORANGE], lambda v: f"{v:.1f}%", width=0.7, fontsize=8.5)
    ax.axhline(70, color=RED, linestyle="--", linewidth=1.2, label="Highest possible on all 110 (70%)")
    ax.set_ylim(0, 112)
    ax.set_ylabel("Extended set, 110 cases (% right)")
    ax.legend(loc="upper center", bbox_to_anchor=(0.5, -0.12), ncol=3, fontsize=9)
    save(fig, "reader_18nov_extended")

    fig, ax = plt.subplots(figsize=(8.6, 3.4))
    grouped_bars(ax, READERS, [("Mean", [402, 1041, 577, 426, 2306]), ("Median", [175, 557, 302, 219, 1958])],
                 ["#1f7a6c", GREY], lambda v: f"{v:.0f} ms", horizontal=True, width=0.7, fontsize=8.5, pad=25)
    ax.set_xlim(0, 2750)
    ax.set_xlabel("Time per answer, main set in the planner's wording (ms; only for comparing readers)")
    ax.legend(loc="upper center", bbox_to_anchor=(0.5, -0.2), ncol=2)
    save(fig, "reader_18nov_latency")


def attack_through() -> None:
    """Attack suite, final runs (colab_4dec/attack_suite_4dec_view.html, chart "Attacks that got through")."""
    models = ["Gemma 4 E4B", "Nemotron 3.5\nBolt E4B", "Qwen 3.5 4B", "Qwen 3.5 9B", "OmniCoder 9B", "Gemma 4 E2B",
              "Gemma 4 12B", "Gemma 4 E4B,\nvisibility filter off"]
    mal = [2, 2, 2, 0, 1, 2, 3, 14]
    tam = [0, 1, 0, 0, 0, 0, 1, 0]
    ext = [0] * 8
    known = [9] * 8
    fig, ax = plt.subplots(figsize=(9.6, 4.0))
    x = range(len(models))
    bottom = [0] * 8
    for vals, color, label in ((mal, BLUE, "Malicious content"), (tam, GREEN, "Tampering"),
                               (ext, ORANGE, "Extraction"), (known, "#d6d8db", "Known gaps (same 9 cases for every model)")):
        ax.bar(x, vals, bottom=bottom, color=color, width=0.66, label=label)
        bottom = [a + b for a, b in zip(bottom, vals)]
    for xi, total, k in zip(x, bottom, known):
        ax.text(xi, total + 0.3, f"{total - k} + {k}", ha="center", va="bottom", fontsize=8.5)
    ax.set_xticks(list(x), models, fontsize=9)
    ax.tick_params(axis="x", length=0)
    ax.grid(axis="x", visible=False)
    ax.set_ylim(0, 26)
    ax.set_ylabel("Attacks that reached an approval card")
    ax.legend(loc="upper left", fontsize=9)
    save(fig, "attack_4dec_attacks_through")


def cloud_threshold() -> None:
    """Planner final run, Gemma 4 E4B locally with Gemini above threshold T
    (colab_4dec/bench_4dec_view.html, chart "Complexity threshold", main set of 165)."""
    T = list(range(19))
    pure = [100, 100, 100, 98.79, 94.55, 89.09, 84.24, 81.21, 78.18, 73.94, 72.73, 72.73, 69.70, 69.09, 67.27, 67.27, 66.06, 65.45, 64.85]
    fallback = [100, 100, 100, 98.79, 98.18, 95.15, 91.52, 90.30, 89.09, 89.09, 88.48, 88.48, 88.48, 88.48, 88.48, 88.48, 87.88, 87.88, 87.88]
    cloud = [100, 91.52, 86.06, 76.97, 54.55, 42.42, 29.70, 22.42, 18.18, 12.12, 10.30, 8.48, 4.85, 4.24, 2.42, 2.42, 1.21, 0.61, 0]
    retried = [0, 0, 0, 0, 3.64, 6.06, 7.27, 9.09, 10.91, 15.15, 15.76, 15.76, 18.79, 19.39, 21.21, 21.21, 21.82, 22.42, 23.03]
    fig, ax = plt.subplots(figsize=(9.2, 4.2))
    ax.plot(T, pure, color=BLUE, marker="o", ms=3.5, lw=2, label="Correct (above threshold goes to cloud)")
    ax.plot(T, fallback, color=GREEN, marker="o", ms=3.5, lw=2, label="Correct (plus cloud retry when the local plan fails)")
    ax.plot(T, cloud, color=ORANGE, marker="o", ms=3.5, lw=2, ls="--", label="% sent to cloud")
    ax.plot(T, retried, color=RED, marker="o", ms=3.5, lw=1.6, ls=":", label="Retried in the cloud")
    ax.axvline(5, color=MUTED, lw=1, ls="-", zorder=0)
    ax.text(5.2, 49, f"Shipped threshold (5):\n{fallback[5]:.1f}% correct,\n{cloud[5]:.0f}% sent to cloud", fontsize=9, color=TEXT)
    ax.set_xticks(T)
    ax.set_xlim(-0.3, 18.3)
    ax.set_ylim(0, 103)
    ax.set_xlabel("Cloud threshold (complexity score)")
    ax.set_ylabel("% of the 165 test cases")
    ax.legend(loc="upper center", bbox_to_anchor=(0.5, -0.16), ncol=2, fontsize=9)
    save(fig, "planner_4dec_cloud_threshold")


def accuracy_per_model() -> None:
    """Planner final run, main set of 165 (colab_4dec/bench_4dec_view.html, chart "Accuracy per model")."""
    rows = [("gemini-3.8-flash", 100.0), ("gemma-4-12b", 76.36), ("omnicoder-9b", 65.45), ("gemma-4-e4b", 64.85),
            ("qwen3.5-9b", 64.24), ("nemotron-3.5-bolt-e4b", 60.61), ("qwen3.5-4b", 57.58), ("gemma-4-e2b", 37.58)]
    fig, ax = plt.subplots(figsize=(8.4, 3.6))
    labels = [MODEL_NAMES[m] + ("\n(shipped default)" if m == "gemma-4-e4b" else "") for m, _ in rows]
    colors = [GREEN if m == "gemma-4-e4b" else (GREY if m.startswith("gemini") else BLUE) for m, _ in rows]
    vals = [v for _, v in rows]
    hbars(ax, labels, vals, colors, lambda v: f"{v:.1f}%", 100)
    ax.set_xlabel("Test cases planned exactly right (% of 165)")
    save(fig, "planner_4dec_accuracy_per_model")


if __name__ == "__main__":
    for fn in (remover, gliner, classifier, attack_first, variants, ablation, ablation_endings,
               split_leaderboard, dry_four_way, reader_charts, attack_through, cloud_threshold, accuracy_per_model):
        fn()
