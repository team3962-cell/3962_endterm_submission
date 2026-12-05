#!/usr/bin/env python3
"""Replace vendor/access_layer/ with a clean copy of src/access_layer/ (no __pycache__)."""

from __future__ import annotations

import argparse
import shutil
from pathlib import Path

PACKAGE_ROOT = Path(__file__).resolve().parent.parent.parent


def refresh_vendor(src_access_layer: Path) -> int:
    src = src_access_layer.resolve()
    if not src.is_dir() or not (src / "__init__.py").exists():
        raise SystemExit(f"ERROR: {src} does not look like an access_layer package directory.")

    dst = PACKAGE_ROOT / "vendor" / "access_layer"
    if dst.exists():
        shutil.rmtree(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)

    shutil.copytree(
        src,
        dst,
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo"),
    )
    count = sum(1 for p in dst.rglob("*") if p.is_file())
    print(f"Copied {count} files into {dst.relative_to(PACKAGE_ROOT)}")
    return count


def main() -> int:
    parser = argparse.ArgumentParser(description="Refresh vendor/access_layer from product src/access_layer.")
    parser.add_argument("src_access_layer", type=Path, help="Path to src/access_layer directory.")
    args = parser.parse_args()
    refresh_vendor(args.src_access_layer)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
