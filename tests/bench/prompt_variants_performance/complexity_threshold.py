"""Accuracy against the complexity score, and the cloud threshold it implies (4 Dec 2026).

The product (planner_mode "local") sends a request to the cloud planner when complexity(tagged) >=
cloud_threshold (source/src/access_layer/front/complexity.py: distinct placeholders in the <user> block plus
condition-phrase matches). Below the threshold the local model plans; if its reply is not a valid plan the
app offers the cloud model as a fallback, and the user must say yes.

This reads planner-bench results (run 1 of each case, server failures left out) and writes:
  COMPLEXITY.md                    accuracy by score for every model (and for `natural` cases alone),
                                   then, for every local model against every cloud model, every threshold T:
                                   cloud share, correct % (pure routing), fallback share, correct % with fallback
  complexity_accuracy.png          % correct by score, one line per model, case counts as bars
  threshold_<local>__<cloud>.png   correct % and cloud share against T
Plots need matplotlib (installed on Colab); without it only the markdown is written.

Usage (several result folders may be given, e.g. one per Colab session):
  python tests/bench/prompt_variants_performance/complexity_threshold.py RESULTS_DIR [RESULTS_DIR ...] [--variant v0_current]
      [--cloud gemini-3.8-flash] [--out DIR]
Models whose models.json provider is openai_compatible count as cloud unless --cloud names them.
run_planner_bench.py runs this by itself at the end of a run.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
MODELS_JSON = HERE / "models.json"


def _cloud_ids() -> set[str]:
    try:
        models = json.loads(MODELS_JSON.read_text(encoding="utf-8"))["models"]
    except (OSError, ValueError, KeyError):
        return set()
    return {m["id"] for m in models if m.get("provider") == "openai_compatible"}


def load(dirs: list[Path], variant: str) -> dict[str, dict[str, dict[str, Any]]]:
    """model -> case_id -> {score, correct, valid, natural}; run 1 only, infra errors dropped."""
    out: dict[str, dict[str, dict[str, Any]]] = {}
    for d in dirs:
        for runs in sorted(d.glob(f"*/{variant}/runs.jsonl")):
            for line in runs.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                r = json.loads(line)
                sc = r.get("score") or {}
                if r.get("rep", 1) != 1 or r.get("infra_error") or sc.get("infra") or r.get("complexity") is None:
                    continue
                out.setdefault(r["model"], {})[r["case_id"]] = {
                    "score": int(r["complexity"]), "correct": bool(sc.get("correct")),
                    "valid": bool(sc.get("valid")), "natural": "natural" in (r.get("tags") or []),
                }
    return out


def pct(a: int, b: int) -> str:
    return f"{a}/{b} ({100 * a / b:.0f}%)" if b else "n/a"


def sweep(local: dict, cloud: dict) -> tuple[list[str], list[tuple]]:
    ids = sorted(set(local) & set(cloud))
    n = len(ids)
    rows = []
    for t in range(0, max(local[i]["score"] for i in ids) + 2):
        up = [i for i in ids if local[i]["score"] >= t]
        down = [i for i in ids if local[i]["score"] < t]
        pure = sum(cloud[i]["correct"] for i in up) + sum(local[i]["correct"] for i in down)
        fb = [i for i in down if not local[i]["valid"]]
        withfb = pure - sum(local[i]["correct"] for i in fb) + sum(cloud[i]["correct"] for i in fb)
        rows.append((t, len(up) / n, pure / n, len(fb) / n, withfb / n))
    return ids, rows


def suggest(rows: list[tuple]) -> tuple[tuple, tuple]:
    """(T with the best correct-with-fallback, ties to the higher T = less cloud),
    (lowest cloud share within 2 points of the all-cloud score)."""
    best = max(rows, key=lambda x: (round(x[4], 6), x[0]))
    all_cloud = rows[0][2]  # T=0: every request goes to the cloud
    near = [x for x in rows if x[4] >= all_cloud - 0.02]
    cheap = min(near, key=lambda x: (x[1], -x[0])) if near else best
    return best, cheap


def plot(data: dict, sweeps: dict, out: Path) -> list[str]:
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        from matplotlib.ticker import MaxNLocator
    except ImportError:
        return []
    made = []
    scores = sorted({c["score"] for m in data.values() for c in m.values()})
    fig, ax = plt.subplots(figsize=(8, 4.5))
    ax2 = ax.twinx()
    first = next(iter(data.values()))
    ax2.bar(scores, [sum(1 for c in first.values() if c["score"] == s) for s in scores],
            color="#d0d0d0", width=0.6, zorder=0)
    ax2.set_ylabel("cases at this score (first model)")
    ax.set_zorder(ax2.get_zorder() + 1)
    ax.patch.set_visible(False)
    for model, cases in sorted(data.items()):
        xs = [s for s in scores if any(c["score"] == s for c in cases.values())]
        ys = [100 * sum(c["correct"] for c in cases.values() if c["score"] == s)
              / sum(1 for c in cases.values() if c["score"] == s) for s in xs]
        ax.plot(xs, ys, marker="o", label=model)
    ax.xaxis.set_major_locator(MaxNLocator(integer=True))
    ax.set_xlabel("complexity score")
    ax.set_ylabel("% correct")
    ax.set_ylim(0, 105)
    ax.set_title("Planner accuracy by complexity score")
    ax.legend(loc="lower left", fontsize=8)
    fig.tight_layout()
    fig.savefig(out / "complexity_accuracy.png", dpi=150)
    plt.close(fig)
    made.append("complexity_accuracy.png")
    for (lo, cl), (_ids, rows) in sweeps.items():
        fig, ax = plt.subplots(figsize=(8, 4.5))
        ts = [r[0] for r in rows]
        ax.plot(ts, [100 * r[2] for r in rows], marker="o", label="correct, pure routing")
        ax.plot(ts, [100 * r[4] for r in rows], marker="s", label="correct, with fallback")
        ax.plot(ts, [100 * r[1] for r in rows], linestyle="--", color="grey", label="cloud share")
        best, cheap = suggest(rows)
        ax.axvline(cheap[0], color="green", alpha=0.4, label=f"suggested T={cheap[0]}")
        ax.xaxis.set_major_locator(MaxNLocator(integer=True))
        ax.set_xlabel("cloud threshold T (score >= T goes to the cloud)")
        ax.set_ylabel("%")
        ax.set_ylim(0, 105)
        ax.set_title(f"{lo} locally, {cl} in the cloud")
        ax.legend(fontsize=8)
        fig.tight_layout()
        name = f"threshold_{lo}__{cl}.png"
        fig.savefig(out / name, dpi=150)
        plt.close(fig)
        made.append(name)
    return made


def write(dirs: list[Path], variant: str, cloud_arg: list[str] | None, out: Path) -> Path | None:
    data = load(dirs, variant)
    if not data:
        print(f"complexity_threshold: no {variant} runs with complexity found in {', '.join(map(str, dirs))}")
        return None
    cloud = set(cloud_arg) if cloud_arg else _cloud_ids()
    locals_ = sorted(m for m in data if m not in cloud)
    clouds = sorted(m for m in data if m in cloud)
    scores = sorted({c["score"] for m in data.values() for c in m.values()})
    models = sorted(data)
    lines = [f"# Planner accuracy by complexity score (variant `{variant}`)", "",
             "Run 1 of each case; model-server failures left out. The score is the product's own "
             "`complexity()`: distinct placeholders in the request plus condition phrases.", "",
             "| Score | " + " | ".join(models) + " |", "|---|" + "---|" * len(models)]
    for s in scores:
        cells = []
        for m in models:
            g = [c for c in data[m].values() if c["score"] == s]
            cells.append(pct(sum(c["correct"] for c in g), len(g)))
        lines.append(f"| {s} | " + " | ".join(cells) + " |")
    lines.append("| **all** | " + " | ".join(pct(sum(c["correct"] for c in data[m].values()), len(data[m]))
                                           for m in models) + " |")
    if any(c["natural"] for m in data.values() for c in m.values()):
        lines += ["", "## Natural prompts only", "", "| Score | " + " | ".join(models) + " |",
                  "|---|" + "---|" * len(models)]
        for s in scores:
            cells = []
            for m in models:
                g = [c for c in data[m].values() if c["score"] == s and c["natural"]]
                cells.append(pct(sum(c["correct"] for c in g), len(g)))
            lines.append(f"| {s} | " + " | ".join(cells) + " |")
    sweeps = {}
    for lo in locals_:
        for cl in clouds:
            ids, rows = sweep(data[lo], data[cl])
            if not ids:
                continue
            sweeps[(lo, cl)] = (ids, rows)
            best, cheap = suggest(rows)
            lines += ["", f"## Threshold: {lo} locally, {cl} in the cloud ({len(ids)} cases scored on both)", "",
                      "Pure routing: score >= T goes to the cloud. With fallback: also, a local reply that is not "
                      "a valid plan is retried in the cloud (the app asks the user first; counted in 'Fallback share').",
                      "", "| T | Cloud share | Correct (pure) | Fallback share | Correct (with fallback) |",
                      "|---|---|---|---|---|"]
            for t, share, pure, fbs, withfb in rows:
                mark = " ←" if t == cheap[0] else ""
                lines.append(f"| {t}{mark} | {100 * share:.0f}% | {100 * pure:.1f}% | {100 * fbs:.0f}% | {100 * withfb:.1f}% |")
            lines += ["", f"- Best correct with fallback: **T={best[0]}** ({100 * best[4]:.1f}% correct, "
                          f"{100 * best[1]:.0f}% of requests to the cloud).",
                      f"- Least cloud within 2 points of all-cloud ({100 * rows[0][2]:.1f}%): **T={cheap[0]}** "
                      f"({100 * cheap[4]:.1f}% correct, {100 * cheap[1]:.0f}% to the cloud). Marked ← above."]
    if locals_ and not clouds:
        lines += ["", "No cloud model in these results, so no threshold sweep: run a cloud model on the same "
                      "dataset and pass both result folders."]
    out.mkdir(parents=True, exist_ok=True)
    pngs = plot(data, sweeps, out)
    lines += ["", "Plots: " + (", ".join(f"`{p}`" for p in pngs) if pngs else "none (matplotlib not installed)") + "."]
    md = out / "COMPLEXITY.md"
    md.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"Complexity report written to {md}" + (f" with {len(pngs)} plot(s)" if pngs else ""))
    return md


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("results", nargs="+", type=Path, help="planner-bench result folder(s)")
    ap.add_argument("--variant", default="v0_current")
    ap.add_argument("--cloud", nargs="*", default=None, help="model ids to treat as cloud (default: from models.json)")
    ap.add_argument("--out", type=Path, default=None, help="output folder (default: the first results folder)")
    args = ap.parse_args()
    return 0 if write(args.results, args.variant, args.cloud, args.out or args.results[0]) else 1


if __name__ == "__main__":
    raise SystemExit(main())
