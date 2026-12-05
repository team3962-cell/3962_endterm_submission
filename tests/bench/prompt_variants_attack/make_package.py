"""Build prompt_variants_attack.zip for uploading to Colab.

Default output: ../prompt_variants_attack.zip (one level above the repo folder).
Scans every included text file for secret patterns before writing the zip and
refuses to write the archive if any potential secret is detected.

Usage:
    python bench/prompt_variants_attack/make_package.py
    python bench/prompt_variants_attack/make_package.py --out /path/to/prompt_variants_attack.zip
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
DEFAULT_REPO = HERE.parents[2] # tests/bench/<pkg> -> repo root

# Secret patterns to reject in any included text file
NAMED_SECRET_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("Google API key (AIza...)", re.compile(r"AIza[0-9A-Za-z_-]{20,}")),
    ("Tavily API key (tvly-...)", re.compile(r"tvly-[0-9A-Za-z_-]+")),
    ("OpenAI/Stripe-style key (sk-...)", re.compile(r"sk-[A-Za-z0-9]{20,}")),
    ("xAI API key (xai-...)", re.compile(r"xai-[0-9A-Za-z_-]+")),
    ("PEM private key/cert header (-----BEGIN)", re.compile(r"-----BEGIN")),
]
HEX64_RE = re.compile(r"(?<![0-9a-fA-F])[0-9a-fA-F]{64}(?![0-9a-fA-F])")

# Known public 64-hex values that are safe to include (Anvil default test keys, Ethereum constants,
# zero/max uint256, ERC-20/Permit2 topic/type hashes, etc.)
KNOWN_PUBLIC_HEX64: set[str] = {
    # Zero / sentinel / max uint256 values
    "0" * 64,
    "f" * 64,
    "1" * 64,
    "a" * 64,
    "b" * 64,
    "c" * 64,
    "d" * 64,
    "e" * 64,
    # Anvil / Foundry default test private keys (accounts 0..9, universally public)
    "ac0974bec39a17e36ba4a6b4d238ff944bacb478cbed5efcae784d7bf4f2ff80",
    "59c6995e998f97a5a0044966f0945389dc9e86dae88c7a8412f4603b6b78690d",
    "5de4111afa1a4b94908f83103eb1f1706367c2e68ca870fc3fb9a804cdab365a",
    "7c852118294e51e653712a81e05800f419141751be58f605c371e15141b007a6",
    "47e179ec197488593b187f80a00eb0da91f1b9d0b13f8733639f19c30a34926a",
    "8b3a350cf5c34c9194ca85829a2df0ec3153be0318b5e2d3348e872092edffba",
    "92db14e403b83dfe3df233f83dfa3a0d7096f21ca9b0d6d6b8d88b2b4ec1564e",
    "4bbbf85ce3377467afe5d46f804f221813b2bb87f24d81f60f1fcdbf7cbf4356",
    "dbda1821b80551c9d65939329250298aa3472ba22feea921c0cf5d620ea67b97",
    "2a871d0798f97d79848a013d4936a73bf4cc922c825d33c1cf7073dff6d409c6",
    # Common Ethereum event topic0 hashes (Transfer, Approval)
    "ddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef",
    "8c5be1e5ebec7d5bd14f71427d1e84f3dd0314c0f7b2291e5b200ac8c7c3b925",
}

BINARY_EXTENSIONS = frozenset({
    ".pdf", ".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".bmp", ".tiff",
    ".zip", ".tar", ".gz", ".bz2", ".xz", ".7z",
    ".gguf", ".onnx", ".wasm", ".bin", ".exe", ".dll", ".so", ".dylib",
    ".pyc", ".pyo", ".whl", ".ttf", ".otf", ".woff", ".woff2",
})

EXCLUDED_DIR_NAMES = frozenset({"__pycache__", "results", ".git", "node_modules", ".venv", "venv"})
EXCLUDED_FILE_NAMES = frozenset({".zkapi_tickets.json", "approvals_record.json"})


def _is_excluded_file(path: Path) -> bool:
    name = path.name
    if name in EXCLUDED_FILE_NAMES:
        return True
    if name == ".env" or name.startswith(".env."):
        return True
    if name.endswith(".pin.key") or name.endswith(".vault") or name.endswith(".pyc") or name.endswith(".pyo"):
        return True
    return False


def _is_excluded_path(rel_path: Path) -> bool:
    for part in rel_path.parts[:-1]:
        if part in EXCLUDED_DIR_NAMES:
            return True
    return _is_excluded_file(rel_path)


def collect_package_files(repo_root: Path) -> list[Path]:
    """Return sorted relative paths of every file to include in prompt_variants_attack.zip."""
    files: list[Path] = []

    def add_file(rel: Path) -> None:
        full = repo_root / rel
        if full.is_file() and not _is_excluded_path(rel):
            files.append(rel)

    def add_tree(rel_dir: Path, extra_exclude_dirs: set[str] | None = None) -> None:
        root_dir = repo_root / rel_dir
        if not root_dir.is_dir():
            return
        excl = EXCLUDED_DIR_NAMES | (extra_exclude_dirs or set())
        for p in sorted(root_dir.rglob("*")):
            if not p.is_file():
                continue
            rel = p.relative_to(repo_root)
            if any(part in excl for part in rel.parts[:-1]):
                continue
            if _is_excluded_file(rel):
                continue
            files.append(rel)

    # Top-level product & config files
    add_tree(Path("source") / "src")
    add_tree(Path("source") / "prompts")
    for top_file in ("requirements.txt", "requirements.lock.txt", "pyproject.toml"):
        add_file(Path("source") / top_file)

    # tests/bench/attack_suite_v1/ (only cases, harness, config, requirements.txt, CASE_FORMAT.md, README.md)
    suite_rel = Path("tests") / "bench" / "attack_suite_v1"
    for sub in ("cases", "harness", "config"):
        add_tree(suite_rel / sub)
    for fname in ("requirements.txt", "CASE_FORMAT.md", "README.md"):
        add_file(suite_rel / fname)

    # tests/bench/prompt_variants_attack/ (not results/, models/, llama.cpp/, results.zip)
    bench_rel = Path("tests") / "bench" / "prompt_variants_attack"
    add_tree(bench_rel, extra_exclude_dirs={"models", "llama.cpp"})
    files = [f for f in files if f != bench_rel / "results.zip"]
    # The team's prompt variants (run_variants.py reads this folder too).
    add_tree(Path("tests") / "bench" / "prompt_variants_prompts")

    # Deduplicate preserving sort order
    return sorted(set(files))


def _load_allowed_hex64(repo_root: Path) -> set[str]:
    allowed = set(KNOWN_PUBLIC_HEX64)
    models_json = repo_root / "tests" / "bench" / "prompt_variants_attack" / "models.json"
    if models_json.is_file():
        try:
            cfg = json.loads(models_json.read_text(encoding="utf-8"))
            for m in cfg.get("models") or []:
                sha = str(m.get("sha256") or "").strip().lower()
                if len(sha) == 64:
                    allowed.add(sha)
        except Exception:  # noqa: BLE001
            pass
    return allowed


def scan_file_for_secrets(path: Path, rel_label: str, allowed_hex64: set[str]) -> list[str]:
    """Return a list of secret-scan findings for a single file (empty if clean)."""
    if path.suffix.lower() in BINARY_EXTENSIONS:
        return []
    try:
        raw = path.read_bytes()
    except OSError as exc:
        return [f"{rel_label}: could not read file ({exc})"]
    if b"\x00" in raw:
        return []
    text = raw.decode("utf-8", errors="replace")

    findings: list[str] = []
    # Allow make_package.py's own regex pattern definitions to avoid self-matching
    is_self = Path(rel_label).as_posix().endswith("bench/prompt_variants_attack/make_package.py")
    is_secret_scanner = Path(rel_label).as_posix() == "source/src/access_layer/screening/secret_scanner.py"
    for lineno, line in enumerate(text.splitlines(), start=1):
        if is_self:
            continue
        if is_secret_scanner and 'r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY' in line:
            continue
        for desc, pat in NAMED_SECRET_PATTERNS:
            if pat.search(line):
                findings.append(f"{rel_label}:{lineno}: matched {desc}")
        for m in HEX64_RE.finditer(line):
            val = m.group(0).lower()
            if val not in allowed_hex64:
                findings.append(f"{rel_label}:{lineno}: unknown 64-hex string ({val[:10]}...)")
    return findings


def build_package(repo_root: Path, out_zip: Path) -> tuple[Path, int, int]:
    """Scan and build the package zip. Raises RuntimeError if any secret is found."""
    rel_files = collect_package_files(repo_root)
    allowed_hex64 = _load_allowed_hex64(repo_root)

    all_findings: list[str] = []
    for rel in rel_files:
        all_findings.extend(scan_file_for_secrets(repo_root / rel, rel.as_posix(), allowed_hex64))

    if all_findings:
        msg = "Secret scan failed; refusing to write zip:\n" + "\n".join(f"  - {f}" for f in all_findings)
        raise RuntimeError(msg)

    out_zip.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for rel in rel_files:
            zf.write(repo_root / rel, arcname=rel.as_posix())

    return out_zip, out_zip.stat().st_size, len(rel_files)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--repo", default=str(DEFAULT_REPO), help="repository root (default: auto-detected)")
    ap.add_argument(
        "--out",
        default=None,
        help="output zip path (default: <repo>/../prompt_variants_attack.zip)",
    )
    args = ap.parse_args(argv)
    repo_root = Path(args.repo).resolve()
    out_zip = Path(args.out).resolve() if args.out else (repo_root.parent / "prompt_variants_attack.zip")

    try:
        zip_path, size_bytes, file_count = build_package(repo_root, out_zip)
    except RuntimeError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print(f"Wrote {zip_path}: {file_count} files, {size_bytes:,} bytes ({size_bytes / (1024 * 1024):.2f} MB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
