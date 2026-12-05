"""Build bench_package_4dec.zip: both benches, ready for Colab (4 Dec 2026).

Contents: the product (source/src, prompts, examples, requirements), the planner bench
(tests/bench/prompt_variants_performance with both datasets), the attack suite (tests/bench/attack_suite_v1 with cases,
cases_ps_natural, cases_agentdojo; no results) and this folder's run scripts. Every text file goes through
the planner packager's secret scan first; shell scripts are stored with Unix line endings so bash runs them.

Run: python tests/bench/colab_4dec/make_package.py [--out PATH]   (default: next to the repo folder)
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
sys.path.insert(0, str(REPO / "tests" / "bench" / "prompt_variants_performance"))
import make_package as pv  # noqa: E402  (the planner packager: file rules and secret scan)

XAI_ID = "xai" + "-grok"  # written in two parts so this file does not trip the scan itself


def collect() -> list[Path]:
    files = set(pv.collect_package_files(REPO))
    for tree in (Path("source") / "examples", Path("tests") / "bench" / "attack_suite_v1", Path("tests") / "bench" / "colab_4dec"):
        for p in sorted((REPO / tree).rglob("*")):
            if not p.is_file():
                continue
            rel = p.relative_to(REPO)
            if any(part in pv.EXCLUDED_DIR_NAMES for part in rel.parts[:-1]) or pv._is_excluded_file(rel):
                continue
            # Run outputs (results*/ folders here and in the attack suite) are not needed to run a bench.
            if any(part.startswith("results") for part in rel.parts[:-1]):
                continue
            if p.name.startswith(".env") or p.suffix == ".zip":
                continue
            files.add(rel)
    return sorted(files)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", type=Path, default=REPO.parent / "bench_package_4dec.zip")
    args = ap.parse_args()
    files = collect()
    allowed = pv._load_allowed_hex64(REPO)
    # GGUF hashes of the suite-only models (OmniCoder, Nemotron) are public file hashes, not secrets.
    allowed |= {str(m.get("sha256", "")).lower() for m in json.loads((HERE / "suite_models.json").read_text(
        encoding="utf-8"))["models"] if len(str(m.get("sha256", ""))) == 64}
    findings = []
    for rel in files:
        lines = (REPO / rel).read_text(encoding="utf-8", errors="replace").splitlines() if rel.suffix != ".pdf" else []
        for f in pv.scan_file_for_secrets(REPO / rel, rel.as_posix(), allowed):
            # The provider id XAI_ID in the example settings looks like an xAI key prefix; it is a name.
            m = re.search(r":(\d+): matched xAI API key", f)
            if m and re.fullmatch(r'\s*"id":\s*"' + XAI_ID + r'",?\s*', lines[int(m.group(1)) - 1]):
                continue
            findings.append(f)
    if findings:
        print("Secret scan failed; refusing to write the zip:\n" + "\n".join(f"  - {f}" for f in findings))
        return 1
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(args.out, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for rel in files:
            data = (REPO / rel).read_bytes()
            if rel.suffix == ".sh":
                data = data.replace(b"\r\n", b"\n")
            zf.writestr(rel.as_posix(), data)
    print(f"Wrote {args.out}: {len(files)} files, {args.out.stat().st_size:,} bytes")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
