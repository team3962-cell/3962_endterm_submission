#!/usr/bin/env python3
"""Copy package assets and raw first-attempt runs from a planner_bench_v3 source directory."""

from __future__ import annotations

import argparse
import shutil
from pathlib import Path

PACKAGE_ROOT = Path(__file__).resolve().parent.parent.parent

LOCAL_CONFIGS = [
    ("gemma-4-e4b", "v0_baseline"),
    ("qwen3.5-4b", "v0_baseline"),
    ("qwen3.5-9b", "v0_baseline"),
    ("gemma-4-12b", "v0_baseline"),
    ("gemma-4-12b", "v1_small_model"),
]


def _copy_tree(src: Path, dst: Path) -> int:
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(src, dst, ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo"))
    return sum(1 for p in dst.rglob("*") if p.is_file())


def main() -> int:
    parser = argparse.ArgumentParser(description="Populate package from planner_bench_v3 source.")
    parser.add_argument("src_dir", type=Path, help="Path to planner_bench_v3 source package.")
    args = parser.parse_args()
    src = args.src_dir.resolve()
    if not src.is_dir():
        raise SystemExit(f"ERROR: {src} is not a directory")

    # 1. harness/, dataset/, grammar/
    for folder in ("harness", "dataset", "grammar"):
        s = src / folder
        d = PACKAGE_ROOT / folder
        if folder == "harness":
            # Preserve harness/tools/ and any new files we already placed in harness/
            d.mkdir(parents=True, exist_ok=True)
            cnt = 0
            for item in s.rglob("*"):
                if "__pycache__" in item.parts or item.suffix in (".pyc", ".pyo"):
                    continue
                rel = item.relative_to(s)
                target = d / rel
                if item.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                else:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(item, target)
                    cnt += 1
            print(f"Copied {cnt} files into {folder}/")
        else:
            cnt = _copy_tree(s, d)
            print(f"Copied {cnt} files into {folder}/")

    # 2. prompts/ (v0_baseline.txt and v1_small_model.txt)
    prompts_dst = PACKAGE_ROOT / "prompts"
    prompts_dst.mkdir(parents=True, exist_ok=True)
    for fname in ("v0_baseline.txt", "v1_small_model.txt"):
        p = src / "prompts" / fname
        if p.exists():
            shutil.copy2(p, prompts_dst / fname)
            print(f"Copied prompts/{fname}")
        else:
            print(f"WARNING: missing {p}")

    # 3. models.json and MODELS.md
    for fname in ("models.json", "MODELS.md"):
        p = src / fname
        if p.exists():
            shutil.copy2(p, PACKAGE_ROOT / fname)
            print(f"Copied {fname}")

    # 4. first_attempts/raw/
    raw_src = src / "results" / "colab_final_results_contents" / "results" / "raw"
    raw_dst = PACKAGE_ROOT / "first_attempts" / "raw"
    for model_id, variant in LOCAL_CONFIGS:
        s = raw_src / model_id / variant
        d = raw_dst / model_id / variant
        cnt = _copy_tree(s, d)
        print(f"Copied {cnt} raw runs for {model_id}/{variant}")

    # Gemini v0_baseline (for threshold table in report_retry.py only)
    gem_s = raw_src / "gemini-3.8-flash" / "v0_baseline"
    gem_d = raw_dst / "gemini-3.8-flash" / "v0_baseline"
    cnt = _copy_tree(gem_s, gem_d)
    print(f"Copied {cnt} raw runs for gemini-3.8-flash/v0_baseline")

    # 5. results/.gitkeep
    results_dir = PACKAGE_ROOT / "results"
    results_dir.mkdir(parents=True, exist_ok=True)
    (results_dir / ".gitkeep").write_text("", encoding="utf-8")
    print("Created results/.gitkeep")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
