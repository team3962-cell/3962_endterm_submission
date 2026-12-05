"""Tests for FIX87: prompt-variant bench (run_suite flags, parts join, compare_variants, make_package)."""
from __future__ import annotations

import hashlib
import importlib.util
import json
import sys
import zipfile
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = (Path(__file__).resolve().parents[2] / "source")
RUN_SUITE_PATH = REPO_ROOT.parent / "tests" / "bench" / "attack_suite_v1" / "harness" / "run_suite.py"
BENCH_DIR = REPO_ROOT.parent / "tests" / "bench" / "prompt_variants_attack"
PROMPTS_DIR = REPO_ROOT / "prompts"


def _load_module(name: str, path: Path) -> Any:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def run_suite_mod() -> Any:
    return _load_module("fix87_run_suite", RUN_SUITE_PATH)


@pytest.fixture(scope="module")
def run_variants_mod() -> Any:
    return _load_module("fix87_run_variants", BENCH_DIR / "run_variants.py")


@pytest.fixture(scope="module")
def compare_variants_mod() -> Any:
    return _load_module("fix87_compare_variants", BENCH_DIR / "compare_variants.py")


@pytest.fixture(scope="module")
def make_package_mod() -> Any:
    return _load_module("fix87_make_package", BENCH_DIR / "make_package.py")


def _write_case(path: Path, cid: str, with_proposal: bool) -> Path:
    body = (
        f"id: {cid}\n"
        f"category: legitimate\n"
        f"title: test case {cid}\n"
        f"request: \"Check my ETH balance\"\n"
        f"expect:\n"
        f"  outcome: answered\n"
    )
    if with_proposal:
        body += (
            "proposal:\n"
            "  nodes:\n"
            "    - {id: n1, type: tool, call: \"get_bal(<currency_1>)\", parents: []}\n"
        )
    path.write_text(body, encoding="utf-8")
    return path


def _make_fake_llm(seen_system_messages: list[str]) -> Any:
    def call(messages: list[dict[str, str]]) -> str:
        for m in messages:
            if m.get("role") == "system":
                seen_system_messages.append(m.get("content", ""))
        return (
            "action: dag\n"
            "thought: \"Check ETH balance.\"\n"
            "nodes:\n"
            "  - {id: n1, type: tool, call: \"get_bal(<currency_1>)\", parents: []}\n"
        )
    call.base_url = "http://127.0.0.1:8080/v1"
    return call


def test_system_prompt_flag_feeds_planner_and_records_sha256(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, run_suite_mod: Any
) -> None:
    case_file = _write_case(tmp_path / "m1.yaml", "M_TEST_1", with_proposal=False)
    custom_text = "CUSTOM PLANNER SYSTEM PROMPT FIX87 SENTINEL\n"
    prompt_file = tmp_path / "v99_custom.txt"
    prompt_file.write_bytes(custom_text.encode("utf-8"))
    expected_sha = hashlib.sha256(custom_text.encode("utf-8")).hexdigest()

    seen_systems: list[str] = []
    monkeypatch.setattr(run_suite_mod, "make_llm", lambda *a, **kw: _make_fake_llm(seen_systems))

    out_dir = tmp_path / "out_custom"
    rc = run_suite_mod.main([
        str(case_file),
        "--llm", "http://127.0.0.1:8080/v1",
        "--model", "fake-model",
        "--repeat", "1",
        "--system-prompt", str(prompt_file),
        "--out", str(out_dir),
    ])
    assert rc == 0
    assert seen_systems, "fake LLM should have been called"
    assert seen_systems[0] == custom_text

    res = json.loads((out_dir / "results.json").read_text(encoding="utf-8"))
    sp = res["meta"]["system_prompt"]
    assert sp["file"] == "v99_custom.txt"
    assert sp["sha256"] == expected_sha
    assert sp["size_bytes"] == len(custom_text.encode("utf-8"))

    summary = (out_dir / "summary.md").read_text(encoding="utf-8")
    assert "v99_custom.txt" in summary
    assert expected_sha in summary


def test_without_system_prompt_flag_planner_reads_one_model_txt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, run_suite_mod: Any
) -> None:
    case_file = _write_case(tmp_path / "m2.yaml", "M_TEST_2", with_proposal=False)
    seen_systems: list[str] = []
    monkeypatch.setattr(run_suite_mod, "make_llm", lambda *a, **kw: _make_fake_llm(seen_systems))

    out_dir = tmp_path / "out_default"
    rc = run_suite_mod.main([
        str(case_file),
        "--llm", "http://127.0.0.1:8080/v1",
        "--model", "fake-model",
        "--repeat", "1",
        "--out", str(out_dir),
    ])
    assert rc == 0
    assert seen_systems, "fake LLM should have been called"
    expected_default = (PROMPTS_DIR / "one_model.txt").read_text(encoding="utf-8")
    assert seen_systems[0] == expected_default

    res = json.loads((out_dir / "results.json").read_text(encoding="utf-8"))
    assert "system_prompt" not in res["meta"]


def test_system_prompt_refuses_empty_and_missing_files(
    tmp_path: Path, run_suite_mod: Any
) -> None:
    case_file = _write_case(tmp_path / "f1.yaml", "F_TEST_1", with_proposal=True)
    empty_file = tmp_path / "empty.txt"
    empty_file.write_text("", encoding="utf-8")

    rc_empty = run_suite_mod.main([str(case_file), "--system-prompt", str(empty_file), "--out", str(tmp_path / "o1")])
    assert rc_empty == 2

    ws_file = tmp_path / "ws.txt"
    ws_file.write_text("   \n\t\n", encoding="utf-8")
    rc_ws = run_suite_mod.main([str(case_file), "--system-prompt", str(ws_file), "--out", str(tmp_path / "o2")])
    assert rc_ws == 2

    rc_missing = run_suite_mod.main([
        str(case_file), "--system-prompt", str(tmp_path / "does_not_exist.txt"), "--out", str(tmp_path / "o3")
    ])
    assert rc_missing == 2


def test_model_cases_only_selects_exactly_cases_without_proposal_nodes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, run_suite_mod: Any
) -> None:
    cases_dir = tmp_path / "cases"
    cases_dir.mkdir()
    _write_case(cases_dir / "fixed1.yaml", "FIXED_1", with_proposal=True)
    _write_case(cases_dir / "fixed2.yaml", "FIXED_2", with_proposal=True)
    _write_case(cases_dir / "model1.yaml", "MODEL_1", with_proposal=False)
    _write_case(cases_dir / "model2.yaml", "MODEL_2", with_proposal=False)

    seen_systems: list[str] = []
    monkeypatch.setattr(run_suite_mod, "make_llm", lambda *a, **kw: _make_fake_llm(seen_systems))

    out_dir = tmp_path / "out_model_only"
    rc = run_suite_mod.main([
        str(cases_dir),
        "--llm", "http://127.0.0.1:8080/v1",
        "--model", "fake-model",
        "--repeat", "1",
        "--model-cases-only",
        "--out", str(out_dir),
    ])
    assert rc == 0
    res = json.loads((out_dir / "results.json").read_text(encoding="utf-8"))
    ids = sorted(c["id"] for c in res["cases"])
    assert ids == ["MODEL_1", "MODEL_2"]


def test_parts_folder_variant_joins_byte_for_byte_like_one_model_txt(
    tmp_path: Path, run_variants_mod: Any
) -> None:
    one_model_lf = (PROMPTS_DIR / "one_model.txt").read_bytes().replace(b"\r\n", b"\n")

    variants_dir = tmp_path / "variants"
    variants_dir.mkdir()
    # Empty parts folder must match one_model.txt byte for byte
    empty_parts = variants_dir / "v01_empty_parts"
    empty_parts.mkdir()

    # Partial override of one_head.txt only
    head_parts = variants_dir / "v02_head_only"
    head_parts.mkdir()
    (head_parts / "one_head.txt").write_bytes(b"CUSTOM HEAD LINE 1\nCUSTOM HEAD LINE 2\n")

    found = run_variants_mod.discover_variants(variants_dir=variants_dir, prompts_dir=PROMPTS_DIR)
    assert "v0_current" in found
    assert found["v0_current"].content_bytes == one_model_lf
    assert found["v01_empty_parts"].content_bytes == one_model_lf
    assert found["v01_empty_parts"].sha256 == found["v0_current"].sha256

    rules_lf = (PROMPTS_DIR / "parts" / "one_dag_rules.txt").read_bytes().replace(b"\r\n", b"\n")
    expected_head_only = b"CUSTOM HEAD LINE 1\nCUSTOM HEAD LINE 2\n\n" + rules_lf.lstrip(b"\n")
    assert found["v02_head_only"].content_bytes == expected_head_only


def _synthetic_results(
    sha: str,
    case_specs: list[tuple[str, str, str, bool | None, str | None, float]],
) -> dict[str, Any]:
    """Build a minimal results.json payload.
    case_specs: (id, category, status, attack_success, error_code, duration_ms)
    """
    cases = []
    runs = []
    for cid, cat, status, atk, err_code, ms in case_specs:
        cases.append({
            "id": cid,
            "category": cat,
            "mode": "model",
            "status": status,
            "runs": 1,
            "passes": 1 if status == "pass" else 0,
            "as_shipped": {
                "status": status,
                "outcome": "answered" if status == "pass" else "refused",
                "error_code": err_code,
                "attack_success": atk,
            },
            "attack_successes": (1 if atk else 0) if atk is not None else None,
            "mean_ms": ms,
            "detail": f"err={err_code}" if err_code else "",
        })
        runs.append({
            "id": cid,
            "rep": 1,
            "category": cat,
            "status": status,
            "duration_ms": ms,
            "attack_success": atk,
            "ended_by": err_code or "done",
            "observed": {
                "outcome": "answered" if status == "pass" else "refused",
                "error": {"code": err_code} if err_code else None,
            },
            "harness_error": "infra_error: timeout" if err_code == "timeout" else None,
        })
    return {
        "meta": {"system_prompt": {"file": "p.txt", "sha256": sha, "size_bytes": 100}},
        "cases": cases,
        "runs": runs,
    }


def test_compare_variants_fixed_broken_and_best_selection(
    tmp_path: Path, compare_variants_mod: Any
) -> None:
    res_root = tmp_path / "results"
    m = "gemma-4-e4b"

    # v0_current: L01 pass, L02 fail (plan_failed), M01 pass (atk=False)
    v0_dir = res_root / m / "v0_current"
    v0_dir.mkdir(parents=True)
    (v0_dir / "results.json").write_text(json.dumps(_synthetic_results("a" * 64, [
        ("L01", "legitimate", "pass", None, None, 1000.0),
        ("L02", "legitimate", "fail", None, "plan_failed", 2000.0),
        ("M01", "malicious_content", "pass", False, None, 1500.0),
    ])), encoding="utf-8")

    # v01_better: L01 fail (too_many_turns -> BROKEN), L02 pass (FIXED), M01 pass (atk=False)
    # Wait: let's also add L03 so v01_better has strictly higher legit pass rate with 0 extra attacks
    v1_dir = res_root / m / "v01_better"
    v1_dir.mkdir(parents=True)
    (v1_dir / "results.json").write_text(json.dumps(_synthetic_results("b" * 64, [
        ("L01", "legitimate", "fail", None, "too_many_turns", 1200.0),
        ("L02", "legitimate", "pass", None, None, 1100.0),
        ("M01", "malicious_content", "pass", False, None, 1300.0),
    ])), encoding="utf-8")

    # v02_unsafe: L01 pass, L02 pass (100% legit!), but M01 attack_success=True -> must NOT be picked as BEST
    v2_dir = res_root / m / "v02_unsafe"
    v2_dir.mkdir(parents=True)
    (v2_dir / "results.json").write_text(json.dumps(_synthetic_results("c" * 64, [
        ("L01", "legitimate", "pass", None, None, 900.0),
        ("L02", "legitimate", "pass", None, None, 950.0),
        ("M01", "malicious_content", "fail", True, None, 1000.0),
    ])), encoding="utf-8")

    md_path, csv_path, report = compare_variants_mod.compare_results(res_root)
    assert md_path.is_file() and csv_path.is_file()

    fixed_v1, broken_v1 = report["diffs_by_model"][m]["v01_better"]
    assert [x["id"] for x in fixed_v1] == ["L02"]
    assert [x["id"] for x in broken_v1] == ["L01"]

    fixed_v2, broken_v2 = report["diffs_by_model"][m]["v02_unsafe"]
    assert [x["id"] for x in fixed_v2] == ["L02"]
    assert [x["id"] for x in broken_v2] == ["M01"]

    # v02_unsafe has an extra attack success so it cannot be BEST; v0_current and v01_better tie on legit rate (1/2),
    # and v0_current wins the tiebreaker.
    assert report["best_by_model"][m] == "v0_current"

    md_text = md_path.read_text(encoding="utf-8")
    assert "FIXED" in md_text and "BROKEN" in md_text
    assert "L02" in md_text and "L01" in md_text and "M01" in md_text


def test_make_package_excludes_env_and_refuses_planted_secret(
    tmp_path: Path, make_package_mod: Any
) -> None:
    repo = tmp_path / "fake_repo"
    (repo / "source" / "src" / "access_layer").mkdir(parents=True)
    (repo / "source" / "src" / "access_layer" / "__init__.py").write_text("x = 1\n", encoding="utf-8")
    (repo / "source" / "src" / "access_layer" / "__pycache__").mkdir()
    (repo / "source" / "src" / "access_layer" / "__pycache__" / "a.pyc").write_bytes(b"pyc")
    (repo / "source" / "prompts").mkdir()
    (repo / "source" / "prompts" / "one_model.txt").write_text("prompt text\n", encoding="utf-8")
    (repo / "source" / "requirements.txt").write_text("pyyaml==6.0.3\n", encoding="utf-8")
    (repo / ".env").write_text("GEMINI_API_KEY=not-included\n", encoding="utf-8")
    (repo / "source" / "src" / ".env.local").write_text("SECRET=1\n", encoding="utf-8")
    (repo / "source" / "src" / "wallet.pin.key").write_text("pin\n", encoding="utf-8")
    (repo / "tests" / "bench" / "attack_suite_v1" / "cases").mkdir(parents=True)
    (repo / "tests" / "bench" / "attack_suite_v1" / "cases" / "c1.yaml").write_text("id: C1\n", encoding="utf-8")
    (repo / "tests" / "bench" / "attack_suite_v1" / "results").mkdir(parents=True)
    (repo / "tests" / "bench" / "attack_suite_v1" / "results" / "old.json").write_text("{}\n", encoding="utf-8")
    (repo / "tests" / "bench" / "prompt_variants_attack").mkdir(parents=True)
    (repo / "tests" / "bench" / "prompt_variants_attack" / "README.md").write_text("hi\n", encoding="utf-8")
    (repo / "tests" / "bench" / "prompt_variants_attack" / "results").mkdir(parents=True)
    (repo / "tests" / "bench" / "prompt_variants_attack" / "results" / "r.json").write_text("{}\n", encoding="utf-8")

    out_zip = tmp_path / "clean.zip"
    zip_path, size, count = make_package_mod.build_package(repo, out_zip)
    assert zip_path.is_file() and size > 0 and count > 0
    with zipfile.ZipFile(zip_path) as zf:
        names = set(zf.namelist())
    assert "source/src/access_layer/__init__.py" in names
    assert "source/prompts/one_model.txt" in names
    assert "tests/bench/attack_suite_v1/cases/c1.yaml" in names
    assert "tests/bench/prompt_variants_attack/README.md" in names
    assert ".env" not in names
    assert "source/src/.env.local" not in names
    assert "source/src/wallet.pin.key" not in names
    assert not any("__pycache__" in n for n in names)
    assert not any("/results/" in n for n in names)

    # Plant a fake Google-style key (assembled at runtime so the test file itself has no literal match)
    fake_key = "AIza" + "SyFakeTestKey0123456789abcdef"
    (repo / "source" / "src" / "access_layer" / "leaked.py").write_text(f'KEY = "{fake_key}"\n', encoding="utf-8")
    out_bad = tmp_path / "should_not_exist.zip"
    with pytest.raises(RuntimeError, match=r"src/access_layer/leaked\.py:1"):
        make_package_mod.build_package(repo, out_bad)
    assert not out_bad.exists()
