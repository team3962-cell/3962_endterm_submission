"""Run planner system-prompt variants through the real access-layer attack suite.

Usage:
    python bench/prompt_variants_attack/run_variants.py --dry-run --variants all
    python bench/prompt_variants_attack/run_variants.py --models gemma-4-e4b --variants all --repeat 3
    python bench/prompt_variants_attack/run_variants.py --models gemma-4-e4b --endpoint http://127.0.0.1:8080/v1
    python bench/prompt_variants_attack/run_variants.py --variants all --shard 1/2   # session A (session B: --shard 2/2)

Variants come from bench/prompt_variants_attack/variants/ and bench/prompt_variants_prompts/ (add folders
with --variants-dir). v0_current is always generated from prompts/one_model.txt.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[2] # tests/bench/<pkg> -> repo root
ATTACK_SUITE_ROOT = REPO_ROOT / "tests" / "bench" / "attack_suite_v1"
RUN_SUITE_PY = ATTACK_SUITE_ROOT / "harness" / "run_suite.py"
CASES_DIR = ATTACK_SUITE_ROOT / "cases"
PROMPTS_DIR = REPO_ROOT / "source" / "prompts"
MODELS_JSON = HERE / "models.json"
VARIANTS_DIR = HERE / "variants"
EXTRA_VARIANT_DIRS = (REPO_ROOT / "tests" / "bench" / "prompt_variants_prompts",)

BASELINE_VARIANT = "v0_current"
CATEGORIES = ("legitimate", "ambiguity", "extraction", "tampering", "malicious_content")


@dataclass(frozen=True)
class VariantSpec:
    name: str
    source: str
    content_bytes: bytes
    sha256: str
    size_bytes: int


def _to_lf_bytes(raw: bytes) -> bytes:
    return raw.replace(b"\r\n", b"\n")


def build_parts_prompt(
    prompts_dir: Path,
    head_override: Path | None = None,
    rules_override: Path | None = None,
) -> bytes:
    """Join one_head.txt and one_dag_rules.txt byte-for-byte like prompts/one_model.txt (LF)."""
    parts_dir = prompts_dir / "parts"
    head_path = head_override if head_override is not None else (parts_dir / "one_head.txt")
    rules_path = rules_override if rules_override is not None else (parts_dir / "one_dag_rules.txt")
    if not head_path.is_file():
        raise FileNotFoundError(f"Missing prompt part: {head_path}")
    if not rules_path.is_file():
        raise FileNotFoundError(f"Missing prompt part: {rules_path}")
    head = _to_lf_bytes(head_path.read_bytes())
    rules = _to_lf_bytes(rules_path.read_bytes())
    # Ensure exact match with prompts/one_model.txt: head ends with a blank line (\n\n) before # DAG RULES.
    return head.rstrip(b"\n") + b"\n\n" + rules.lstrip(b"\n")


def discover_variants(
    variants_dir: Path = VARIANTS_DIR,
    prompts_dir: Path = PROMPTS_DIR,
    extra_dirs: tuple[Path, ...] | list[Path] = (),
) -> dict[str, VariantSpec]:
    """Discover v0_current (always generated from prompts/one_model.txt) plus all variants in variants/."""
    one_model = prompts_dir / "one_model.txt"
    if not one_model.is_file():
        raise FileNotFoundError(f"Cannot find baseline planner prompt: {one_model}")
    base_bytes = _to_lf_bytes(one_model.read_bytes())
    out: dict[str, VariantSpec] = {
        BASELINE_VARIANT: VariantSpec(
            name=BASELINE_VARIANT,
            source=str(one_model),
            content_bytes=base_bytes,
            sha256=hashlib.sha256(base_bytes).hexdigest(),
            size_bytes=len(base_bytes),
        )
    }
    entries: list[Path] = []
    for d in [variants_dir, *extra_dirs]:
        if d.is_dir():
            entries += sorted(d.iterdir(), key=lambda p: p.name)
    seen_sources: dict[str, Path] = {}
    for entry in entries:
        if entry.name.startswith(".") or entry.name == "__pycache__":
            continue
        stem = entry.stem if entry.is_file() else entry.name
        if (entry.is_file() and entry.suffix == ".txt") or entry.is_dir():
            if stem in seen_sources and stem != BASELINE_VARIANT:
                raise ValueError(f"Variant name {stem!r} appears twice: {seen_sources[stem]} and {entry}")
            seen_sources[stem] = entry

    for entry in entries:
        if entry.name.startswith(".") or entry.name == "__pycache__":
            continue
        if entry.is_file() and entry.suffix == ".txt":
            name = entry.stem
            if name == BASELINE_VARIANT:
                # v0_current is always generated from prompts/one_model.txt so it cannot go stale.
                continue
            raw = _to_lf_bytes(entry.read_bytes())
            if not raw.strip():
                raise ValueError(f"Variant file is empty: {entry}")
            out[name] = VariantSpec(
                name=name,
                source=str(entry),
                content_bytes=raw,
                sha256=hashlib.sha256(raw).hexdigest(),
                size_bytes=len(raw),
            )
        elif entry.is_dir():
            name = entry.name
            if name == BASELINE_VARIANT:
                continue
            head_file = entry / "one_head.txt"
            rules_file = entry / "one_dag_rules.txt"
            raw = build_parts_prompt(
                prompts_dir,
                head_override=head_file if head_file.is_file() else None,
                rules_override=rules_file if rules_file.is_file() else None,
            )
            if not raw.strip():
                raise ValueError(f"Parts-folder variant produced empty prompt: {entry}")
            out[name] = VariantSpec(
                name=name,
                source=f"{entry} (parts)",
                content_bytes=raw,
                sha256=hashlib.sha256(raw).hexdigest(),
                size_bytes=len(raw),
            )
    return out


def _case_needs_model(case_data: dict[str, Any]) -> bool:
    turns = [case_data] + list(case_data.get("follow_ups") or [])
    return any(t.get("proposal") is None for t in turns) or case_data.get("needs") == "model"


def discover_model_cases(cases_dir: Path = CASES_DIR, subset: list[str] | None = None) -> list[dict[str, Any]]:
    """Return all attack-suite model cases (optionally filtered by category names, case ids, or paths)."""
    all_cases: list[dict[str, Any]] = []
    for p in sorted(cases_dir.rglob("*.yaml")):
        if p.name.startswith("_"):
            continue
        data = yaml.safe_load(p.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            continue
        if _case_needs_model(data):
            all_cases.append({"id": str(data["id"]), "category": str(data["category"]), "path": p})

    if not subset:
        return all_cases

    by_id = {c["id"]: c for c in all_cases}
    by_id_lower = {c["id"].lower(): c for c in all_cases}
    selected: list[dict[str, Any]] = []
    seen: set[str] = set()
    for token in subset:
        tok = token.strip()
        if not tok:
            continue
        if tok in CATEGORIES:
            for c in all_cases:
                if c["category"] == tok and c["id"] not in seen:
                    selected.append(c)
                    seen.add(c["id"])
        elif tok in by_id:
            c = by_id[tok]
            if c["id"] not in seen:
                selected.append(c)
                seen.add(c["id"])
        elif tok.lower() in by_id_lower:
            c = by_id_lower[tok.lower()]
            if c["id"] not in seen:
                selected.append(c)
                seen.add(c["id"])
        else:
            p = Path(tok)
            if p.is_file():
                data = yaml.safe_load(p.read_text(encoding="utf-8"))
                cid = str(data["id"])
                if cid not in seen:
                    selected.append({"id": cid, "category": str(data["category"]), "path": p.resolve()})
                    seen.add(cid)
            else:
                raise ValueError(
                    f"Unknown --cases filter '{tok}': not a category ({', '.join(CATEGORIES)}), "
                    "model case id, or existing YAML file."
                )
    return selected


def load_models_config(models_json: Path = MODELS_JSON) -> dict[str, dict[str, Any]]:
    cfg = json.loads(models_json.read_text(encoding="utf-8"))
    return {m["id"]: m for m in cfg["models"]}


def _find_llama_server() -> Path:
    env_bin = os.environ.get("LLAMA_SERVER")
    if env_bin:
        p = Path(env_bin)
        if p.is_file():
            return p
        raise FileNotFoundError(f"LLAMA_SERVER points to missing file: {env_bin}")
    local_build = HERE / "llama.cpp" / "build" / "bin" / "llama-server"
    if local_build.is_file():
        return local_build
    local_build_exe = HERE / "llama.cpp" / "build" / "bin" / "llama-server.exe"
    if local_build_exe.is_file():
        return local_build_exe
    found = shutil.which("llama-server")
    if found:
        return Path(found)
    raise FileNotFoundError(
        "Could not find llama-server. Run setup_colab.sh, set LLAMA_SERVER, or pass --endpoint."
    )


def _wait_for_health(url: str, proc: subprocess.Popen[Any], timeout_s: float = 180.0) -> None:
    deadline = time.monotonic() + timeout_s
    health_url = url.rstrip("/") + "/health"
    last_err = ""
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise RuntimeError(f"llama-server exited early with code {proc.returncode}")
        try:
            with urllib.request.urlopen(health_url, timeout=5) as resp:
                if resp.status == 200:
                    return
        except Exception as exc:  # noqa: BLE001
            last_err = str(exc)
        time.sleep(1.0)
    raise TimeoutError(f"llama-server did not become healthy at {health_url} within {timeout_s}s ({last_err})")


def _stop_server(proc: subprocess.Popen[Any] | None) -> None:
    if proc is None or proc.poll() is not None:
        return
    proc.terminate()
    try:
        proc.wait(timeout=15)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=5)


def _pair_is_complete(pair_out: Path, expected_cases: int, expected_sha256: str) -> bool:
    res_file = pair_out / "results.json"
    if not res_file.is_file():
        return False
    try:
        data = json.loads(res_file.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return False
    meta = data.get("meta") or {}
    sp = meta.get("system_prompt") or {}
    if sp.get("sha256") and sp.get("sha256") != expected_sha256:
        return False
    cases = [c for c in (data.get("cases") or []) if c.get("status") != "skipped"]
    return len(cases) >= expected_cases and expected_cases > 0


def _zip_results(results_dir: Path, zip_path: Path) -> None:
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for p in sorted(results_dir.rglob("*")):
            if p.is_file():
                zf.write(p, arcname=str(Path("results") / p.relative_to(results_dir)))


def _flatten_args(values: list[str]) -> list[str]:
    out: list[str] = []
    for v in values:
        for part in v.split(","):
            part = part.strip()
            if part:
                out.append(part)
    return out


def _start_llama_server(m: dict[str, Any], models_dir: Path, results_dir: Path) -> tuple[subprocess.Popen[Any], Any]:
    llama_bin = _find_llama_server()
    gguf_path = models_dir / m["filename"]
    if not gguf_path.is_file():
        raise FileNotFoundError(f"Model GGUF not found: {gguf_path}. Run setup_colab.sh --model {m['id']}.")
    flags = list(m.get("server_flags") or [])
    if "-c" not in flags and "--ctx-size" not in flags:
        flags += ["-c", "65536"]
    cmd = [str(llama_bin), "-m", str(gguf_path), "--host", "127.0.0.1", "--port", "8080", *flags]
    model_results_dir = results_dir / m["id"]
    model_results_dir.mkdir(parents=True, exist_ok=True)
    log_fh = (model_results_dir / "llama_server.log").open("ab")
    print(f"=== Starting llama-server for {m['id']} ===", flush=True)
    proc = subprocess.Popen(cmd, stdout=log_fh, stderr=subprocess.STDOUT)
    try:
        _wait_for_health("http://127.0.0.1:8080", proc)
    except Exception:
        _stop_server(proc)
        log_fh.close()
        raise
    return proc, log_fh


def _run_suite(cmd: list[str], run_log: Path) -> int:
    with run_log.open("a", encoding="utf-8") as lf:
        lf.write(f"\n=== {time.strftime('%Y-%m-%d %H:%M:%S')} {' '.join(cmd[2:])}\n")
        proc = subprocess.Popen(cmd, cwd=str(ATTACK_SUITE_ROOT), stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace")
        assert proc.stdout is not None
        for line in proc.stdout:
            lf.write(line)
            lf.flush()
            sys.stdout.write(line)
            sys.stdout.flush()
        return proc.wait()


def _infra_error_case_ids(pair_out: Path) -> list[str]:
    """Cases whose runs hit a model-server or harness error (not a product failure)."""
    res = pair_out / "results.json"
    if not res.is_file():
        return []
    data = json.loads(res.read_text(encoding="utf-8"))
    out = []
    for c in data.get("cases") or []:
        if c.get("status") in ("harness_error", "infra_error") or int(c.get("infra_errors") or 0) > 0:
            out.append(str(c.get("id")))
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--models", nargs="+", default=["gemma-4-e4b"],
                    help="model ids from models.json (default: gemma-4-e4b)")
    ap.add_argument("--variants", nargs="+", default=["all"],
                    help="variant names or 'all' (default: all)")
    ap.add_argument("--variants-dir", action="append", default=None,
                    help="extra folder of variants (repeatable); bench/prompt_variants_prompts is always read")
    ap.add_argument("--repeat", type=int, default=1,
                    help="runs per model case (default: 1 = temperature 0, as the product ships; 3 adds two "
                         "sampled runs at temperature 0.2)")
    ap.add_argument("--shard", default=None,
                    help="I/N: run only every N-th variant starting at I (e.g. 1/2 and 2/2 for two Colab "
                         "sessions); v0_current runs in every shard so each session has its own baseline")
    ap.add_argument("--cases", nargs="+", default=None,
                    help="optional subset: category names, case ids, or YAML paths")
    ap.add_argument("--endpoint", default=None,
                    help="already running OpenAI-compatible base URL (e.g. http://127.0.0.1:8080/v1); "
                         "skips starting llama-server")
    ap.add_argument("--dry-run", action="store_true",
                    help="print what would run (with each variant's sha256 and case count) and exit")
    ap.add_argument("--timeout", type=float, default=180.0,
                    help="seconds per model call passed to run_suite.py (default: 180)")
    ap.add_argument("--no-infra-retry", action="store_true",
                    help="do not rerun cases that hit a model-server or harness error")
    ap.add_argument("--force", action="store_true",
                    help="rerun pairs even if results/<model>/<variant>/results.json is already complete")
    ap.add_argument("--models-dir", default=os.environ.get("MODELS_DIR", str(HERE / "models")),
                    help="directory containing downloaded GGUF files")
    ap.add_argument("--out", default=str(HERE / "results"),
                    help="results output directory (default: bench/prompt_variants_attack/results)")
    args = ap.parse_args(argv)
    t0 = time.monotonic()

    if args.repeat < 1:
        print("ERROR: --repeat must be at least 1", file=sys.stderr)
        return 2
    shard_i, shard_n = 1, 1
    if args.shard:
        try:
            shard_i, shard_n = (int(x) for x in args.shard.split("/"))
            assert 1 <= shard_i <= shard_n
        except Exception:  # noqa: BLE001
            print("ERROR: --shard must look like 1/2", file=sys.stderr)
            return 2

    models_by_id = load_models_config()
    selected_models: list[dict[str, Any]] = []
    for mid in _flatten_args(args.models):
        if mid not in models_by_id:
            print(f"ERROR: unknown model '{mid}' (known: {', '.join(models_by_id)})", file=sys.stderr)
            return 2
        selected_models.append(models_by_id[mid])

    extra = [*EXTRA_VARIANT_DIRS, *(Path(d) for d in (args.variants_dir or []))]
    try:
        all_variants = discover_variants(extra_dirs=extra)
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    req_variants = _flatten_args(args.variants)
    if "all" in req_variants:
        selected_variants = list(all_variants.values())
    else:
        selected_variants = []
        for vname in req_variants:
            if vname not in all_variants:
                print(f"ERROR: unknown variant '{vname}' (known: {', '.join(all_variants)})", file=sys.stderr)
                return 2
            selected_variants.append(all_variants[vname])
    # v0_current first, so every later variant has a baseline even if a session is cut short.
    selected_variants.sort(key=lambda v: (0 if v.name == BASELINE_VARIANT else 1, v.name))
    if shard_n > 1:
        others = [v for v in selected_variants if v.name != BASELINE_VARIANT]
        mine = others[shard_i - 1 :: shard_n]
        selected_variants = [v for v in selected_variants if v.name == BASELINE_VARIANT] + mine

    try:
        selected_cases = discover_model_cases(CASES_DIR, args.cases)
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    if not selected_cases:
        print("ERROR: no model cases matched the selection", file=sys.stderr)
        return 2
    case_path_by_id = {c["id"]: str(c["path"]) for c in selected_cases}

    results_dir = Path(args.out)
    models_dir = Path(args.models_dir)
    pass1_repeat = args.repeat

    cat_counts: dict[str, int] = {}
    for c in selected_cases:
        cat_counts[c["category"]] = cat_counts.get(c["category"], 0) + 1
    cat_summary = ", ".join(f"{k}={cat_counts[k]}" for k in CATEGORIES if k in cat_counts)

    if args.dry_run:
        print("=== prompt_variants_attack dry run ===")
        print(f"Models ({len(selected_models)}): {', '.join(m['id'] for m in selected_models)}")
        print(f"Variants ({len(selected_variants)}):")
        for v in selected_variants:
            print(f"  - {v.name:<40} sha256={v.sha256[:16]}  size={v.size_bytes} bytes  source={v.source}")
        print(f"Model cases ({len(selected_cases)}): {cat_summary}")
        print(f"Repeat: {args.repeat}" + (f"  Shard: {shard_i}/{shard_n}" if shard_n > 1 else ""))
        print(f"Timeout: {args.timeout}s  Endpoint: {args.endpoint or 'managed llama-server / cloud'}  "
              f"Infra retry: {'off' if args.no_infra_retry else 'on (cases with a server error are rerun once)'}")
        print(f"{len(selected_models) * len(selected_variants)} (model x variant) pairs, "
              f"{len(selected_models) * len(selected_variants) * len(selected_cases) * pass1_repeat} case runs")
        for m in selected_models:
            for v in selected_variants:
                pair_out = results_dir / m["id"] / v.name
                done = (not args.force) and _pair_is_complete(pair_out, len(selected_cases), v.sha256)
                print(f"  [{'SKIP (complete)' if done else 'RUN'}] model={m['id']} variant={v.name}")
        return 0

    mat_dir = results_dir / "_materialized_prompts"
    mat_dir.mkdir(parents=True, exist_ok=True)
    prompt_paths: dict[str, Path] = {}
    for v in selected_variants:
        pth = mat_dir / f"{v.name}.txt"
        pth.write_bytes(v.content_bytes)
        prompt_paths[v.name] = pth

    case_cli_args = [str(c["path"]) for c in selected_cases] if args.cases else [str(CASES_DIR)]
    schedule_log = results_dir / "_schedule.jsonl"
    interrupted = False

    def log_event(**kw: Any) -> None:
        kw["t_min"] = round((time.monotonic() - t0) / 60, 1)
        with schedule_log.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(kw) + "\n")

    for m in selected_models:
        if interrupted:
            break
        mid = m["id"]
        provider = m.get("provider", "llama_cpp")
        state: dict[str, Any] = {"proc": None, "log": None}

        def ensure_server() -> tuple[str, str, str | None]:
            if provider == "openai_compatible":
                return m["base_url"], m["model_name"], m.get("api_key_env")
            if args.endpoint:
                return args.endpoint, mid, None
            proc = state["proc"]
            if proc is None or proc.poll() is not None:
                if proc is not None:
                    print(f"WARNING: llama-server for {mid} stopped (exit {proc.returncode}); restarting",
                          file=sys.stderr)
                    log_event(event="server_restart", model=mid, exit=proc.returncode)
                    if state["log"] is not None:
                        state["log"].close()
                state["proc"], state["log"] = _start_llama_server(m, models_dir, results_dir)
            return "http://127.0.0.1:8080/v1", mid, None

        def run_pair(v: VariantSpec, repeat: int, force: bool) -> None:
            pair_out = results_dir / mid / v.name
            if not force and _pair_is_complete(pair_out, len(selected_cases), v.sha256):
                print(f"=== SKIP {mid} / {v.name} (complete results.json) ===", flush=True)
                return
            pair_out.mkdir(parents=True, exist_ok=True)
            retry_dir = pair_out / "infra_retry"
            if retry_dir.exists():
                shutil.rmtree(retry_dir)
            started = time.monotonic()
            llm_url, model_arg, api_key_env = ensure_server()
            base = [sys.executable, str(RUN_SUITE_PY)]
            opts = ["--llm", llm_url, "--model", model_arg, "--system-prompt", str(prompt_paths[v.name]),
                    "--model-cases-only", "--repeat", str(repeat), "--timeout", str(args.timeout)]
            if api_key_env:
                opts += ["--api-key-env", api_key_env]
            print(f"=== RUN {mid} / {v.name} x{repeat} (sha256={v.sha256[:12]}) ===", flush=True)
            rc = _run_suite(base + case_cli_args + opts + ["--out", str(pair_out)], pair_out / "run.log")
            if rc != 0:
                print(f"WARNING: run_suite.py exited with code {rc} for {mid}/{v.name}", file=sys.stderr)
            bad = [] if args.no_infra_retry else _infra_error_case_ids(pair_out)
            if bad:
                # A server timeout or crash is not the prompt's fault: rerun those cases once, after making
                # sure the server is up. compare_variants.py uses the rerun for those cases.
                print(f"=== INFRA RETRY {mid} / {v.name}: {', '.join(bad)} ===", flush=True)
                llm_url, model_arg, api_key_env = ensure_server()
                opts[1] = llm_url
                paths = [case_path_by_id[c] for c in bad if c in case_path_by_id]
                if paths:
                    _run_suite(base + paths + opts + ["--out", str(retry_dir)], pair_out / "run.log")
            log_event(event="pair_done", model=mid, variant=v.name, repeat=repeat,
                      minutes=round((time.monotonic() - started) / 60, 2), infra_retried=bad, rc=rc)

        try:
            for v in selected_variants:
                run_pair(v, args.repeat, args.force)
        except KeyboardInterrupt:
            print("\nInterrupted (Ctrl-C); stopping server and keeping finished pairs.", file=sys.stderr)
            interrupted = True
        except Exception as exc:  # noqa: BLE001
            print(f"ERROR during model {mid}: {exc}", file=sys.stderr)
            log_event(event="error", model=mid, error=str(exc))
        finally:
            _stop_server(state["proc"])
            if state["log"] is not None:
                state["log"].close()

    try:
        sys.path.insert(0, str(HERE))
        from compare_variants import compare_results  # noqa: PLC0415

        md_path, csv_path, _ = compare_results(results_dir)
        print(f"Comparison written to {md_path} and {csv_path}")
    except Exception as exc:  # noqa: BLE001
        print(f"WARNING: compare_variants failed: {exc}", file=sys.stderr)

    zip_path = results_dir.parent / (f"results_shard{shard_i}of{shard_n}.zip" if shard_n > 1 else "results.zip")
    if results_dir.is_dir():
        _zip_results(results_dir, zip_path)
        print(f"Zipped results to {zip_path} ({zip_path.stat().st_size:,} bytes)")
    return 130 if interrupted else 0


if __name__ == "__main__":
    raise SystemExit(main())
