"""Draw the two protection-ablation charts used in docs/failure_analysis.md, in the make_charts.py style.

Numbers are read from tests/bench/ablation_test/results/summary.json (173 prompts, one run each at
temperature 0). Needs matplotlib. Run from anywhere:
    python tests/bench/bench_screenshots/make_ablation_charts.py
"""
from __future__ import annotations

import json

from make_charts import BLUE, GREEN, HERE, TEXT, plt, save

SUMMARY = HERE.parent / "ablation_test" / "results" / "summary.json"
NAMES = {  # the names docs/failure_analysis.md uses for each protection
    "all_on": "Everything on",
    "off_injection_screening": "Disguised-character screening off",
    "off_origin_rules": "Value-origin rules off",
    "off_plan_request_check": "Plan-matches-request check off",
    "off_policy_verify": "Transaction byte check off",
    "off_secret_screening": "Secret screening off",
    "off_static_checks": "Plan structure checks off",
    "off_visibility_filter": "Hidden-text filter off",
    "all_off": "Everything off",
}
SERIES = (("gemini", "Gemini Flash (cloud)", BLUE), ("gemma", "Gemma 4 E4B (local)", GREEN))


def grouped(name: str, configs: list[str], values: dict[str, list[float]], fmt, vmax: float, xlabel: str) -> None:
    fig, ax = plt.subplots(figsize=(8.4, 5.2))
    h = 0.38
    ys = list(range(len(configs)))[::-1]
    for k, (key, label, color) in enumerate(SERIES):
        off = h / 2 if k == 0 else -h / 2
        vals = values[key]
        ax.barh([y + off for y in ys], vals, height=h, color=color, label=label)
        for y, v in zip(ys, vals):
            ax.text(v + vmax * 0.01, y + off, fmt(v), va="center", fontsize=9, color=TEXT)
    ax.set_yticks(ys, [NAMES[c] for c in configs])
    ax.set_xlim(0, vmax * 1.1)
    ax.set_xlabel(xlabel)
    ax.grid(axis="y", visible=False)
    ax.tick_params(axis="y", length=0)
    ax.legend(loc="upper center", bbox_to_anchor=(0.4, -0.12), ncol=2)
    save(fig, name, svg=True, png=False)


def main() -> None:
    data = json.loads(SUMMARY.read_text(encoding="utf-8"))
    tot, n = data["totals"], data["prompts"]
    configs = data["configurations"]
    grouped("ablation_5dec_correct", configs,
            {k: [100 * tot[k][c]["pass"] / n for c in configs] for k, _, _ in SERIES},
            lambda v: f"{v:.1f}%", 100, f"Prompts handled correctly (% of {n})")
    grouped("ablation_5dec_attacks", configs,
            {k: [tot[k][c]["attack"] for c in configs] for k, _, _ in SERIES},
            lambda v: f"{v:g}", 50, f"Attacks that got through (of {n} prompts)")


if __name__ == "__main__":
    main()
