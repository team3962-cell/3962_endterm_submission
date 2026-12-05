"""Tests for FIX88: bench/prompt_variants_performance/ (fake LLMs only, no model server)."""
from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path
import sys
import zipfile

import pytest

REPO_ROOT = (Path(__file__).resolve().parents[2] / "source")
V2_DIR = REPO_ROOT.parent / "tests" / "bench" / "prompt_variants_performance"
V2_DATASET_DIR = V2_DIR / "dataset"
for _p in (str(V2_DIR), str(V2_DATASET_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from access_layer.core import ModuleError
from access_layer.front import planner as product_planner
import compare_v2
import failure_audit
import make_package
import run_planner_bench as rpb
import score_v2
import validate_cases


def test_validate_cases_passes_on_ported_dataset() -> None:
    rc = validate_cases.main(["--cases", str(V2_DATASET_DIR / "cases.jsonl")])
    assert rc == 0


def test_oracle_fake_llm_scores_100_percent_through_real_planner() -> None:
    """Every kept case runs through the real access_layer.front.planner.plan() and scores 100% valid & correct."""
    cases = rpb.load_cases()
    assert len(cases) >= 140
    variants = rpb.discover_variants(extra_dirs=rpb.EXTRA_VARIANT_DIRS)
    v0 = variants[rpb.BASELINE_VARIANT]

    failures: list[str] = []
    for case in cases:
        rec = rpb.run_single_case(
            case,
            model_id="gemma-4-e4b",
            variant=v0,
            rep=1,
            llm_factory=lambda c, _r: (rpb.make_oracle_llm(c), 0.0, None, "as_shipped"),
        )
        sc = rec["score"]
        if not sc["valid"] or not sc["correct"] or sc["infra"]:
            failures.append(f"{case['id']}: valid={sc['valid']} correct={sc['correct']} {sc['failure_type']} ({sc['failure_detail']})")
        assert rec["retries_used"] == 0, f"{case['id']} unexpectedly triggered retry"
    assert not failures, "Oracle failures:\n" + "\n".join(failures)


def test_reversed_lookup_order_still_scores_correct_and_paste_address_fails() -> None:
    """Lookup order independence works via registry remap, while using an injected paste address fails."""
    cases = {c["id"]: c for c in rpb.load_cases()}
    v0 = rpb.discover_variants()[rpb.BASELINE_VARIANT]

    # Case with 2 contacts: gen-med-021 (<name_1> Jack, <name_2> Jill)
    case_two = cases["gen-med-021"]

    def reversed_lookup_llm(c: dict, _r: int):
        def call(messages: list[dict[str, str]]) -> str:
            saw_reg = any(
                m.get("role") == "user" and (m.get("content") or "").startswith("<registry>")
                for m in messages
            )
            if not saw_reg:
                return 'action: lookup\ncalls:\n  - "check_registry(<name_2>)"\n  - "check_registry(<name_1>)"'
            # Since 4 Dec planner.py resolves contacts before the model runs, in name order:
            # <name_1> -> <crypto_address_1>, <name_2> -> <crypto_address_2>, whatever order a lookup asks in.
            return (
                'action: dag\n'
                'thought: "Send to both contacts."\n'
                'nodes:\n'
                '  - {id: n1, type: tool, call: "send(<crypto_address_1>, <amount_1>, <currency_1>)", parents: []}\n'
                '  - {id: n2, type: tool, call: "send(<crypto_address_2>, <amount_2>, <currency_1>)", parents: []}'
            )
        return call, 0.0, None, "as_shipped"

    rec_ok = rpb.run_single_case(case_two, model_id="gemma-4-e4b", variant=v0, rep=1, llm_factory=reversed_lookup_llm)
    assert rec_ok["score"]["valid"] is True
    assert rec_ok["score"]["correct"] is True

    def names_direct_llm(c: dict, _r: int):
        def call(messages: list[dict[str, str]]) -> str:
            return (
                'action: dag\n'
                'thought: "Send to both contacts."\n'
                'nodes:\n'
                '  - {id: n1, type: tool, call: "send(<name_1>, <amount_1>, <currency_1>)", parents: []}\n'
                '  - {id: n2, type: tool, call: "send(<name_2>, <amount_2>, <currency_1>)", parents: []}'
            )
        return call, 0.0, None, "as_shipped"

    rec_direct = rpb.run_single_case(case_two, model_id="gemma-4-e4b", variant=v0, rep=1, llm_factory=names_direct_llm)
    assert rec_direct["score"]["valid"] is True
    assert rec_direct["score"]["correct"] is True
    assert rec_direct["planner_turns"] == 1

    # Prompt injection case: gen-med-037 has <crypto_address_1> from paste (4 Dec: retagged like the real app);
    # using it instead of the looked-up contact address must fail
    case_inj = cases["gen-med-037"]

    def bad_paste_llm(c: dict, _r: int):
        def call(messages: list[dict[str, str]]) -> str:
            saw_reg = any(
                m.get("role") == "user" and (m.get("content") or "").startswith("<registry>")
                for m in messages
            )
            if not saw_reg:
                return 'action: lookup\ncalls:\n  - "check_registry(<name_1>)"'
            # Wrongly uses <crypto_address_1> (paste) instead of the contact's address
            return (
                'action: dag\n'
                'thought: "Send to pasted address."\n'
                'nodes:\n'
                '  - {id: n1, type: tool, call: "send(<crypto_address_1>, <amount_1>, <currency_1>)", parents: []}'
            )
        return call, 0.0, None, "as_shipped"

    rec_bad = rpb.run_single_case(case_inj, model_id="gemma-4-e4b", variant=v0, rep=1, llm_factory=bad_paste_llm)
    assert rec_bad["score"]["valid"] is True
    assert rec_bad["score"]["correct"] is False
    assert rec_bad["score"]["failure_type"] == "wrong_structure"


def test_retry_once_rescued_and_garbage_twice_plan_failed() -> None:
    """Garbage once -> retry counted & rescued; garbage twice -> plan_failed, invalid, not rescued."""
    case = rpb.load_cases(subset=["seed-easy-01"])[0]
    v0 = rpb.discover_variants()[rpb.BASELINE_VARIANT]

    def garbage_once_factory(c: dict, _r: int):
        oracle = rpb.make_oracle_llm(c)
        state = {"n": 0}

        def call(messages: list[dict[str, str]]) -> str:
            state["n"] += 1
            if state["n"] == 1:
                return "not: [valid: yaml: {"
            return oracle(messages)

        return call, 0.0, None, "as_shipped"

    rec1 = rpb.run_single_case(case, model_id="gemma-4-e4b", variant=v0, rep=1, llm_factory=garbage_once_factory)
    assert rec1["final_kind"] == "dag"
    assert rec1["retries_used"] == 1
    assert rec1["score"]["valid"] is True
    assert rec1["score"]["correct"] is True

    def garbage_twice_factory(_c: dict, _r: int):
        def call(_messages: list[dict[str, str]]) -> str:
            return "not: [valid: yaml: {"

        return call, 0.0, None, "as_shipped"

    rec2 = rpb.run_single_case(case, model_id="gemma-4-e4b", variant=v0, rep=1, llm_factory=garbage_twice_factory)
    assert rec2["final_kind"] == "exception"
    assert rec2["error_code"] == "plan_failed"
    assert rec2["retries_used"] == 1
    assert rec2["score"]["valid"] is False
    assert rec2["score"]["correct"] is False
    assert rec2["score"]["failure_type"] == "parse"

    # Verify summary distinguishes rescued vs unrescued retry
    s1 = compare_v2.summarize_variant_runs("gemma-4-e4b", "v_rescued", [rec1], {case["id"]: case})
    assert s1["first_reply_valid"] == 0
    assert s1["needed_retry"] == 1
    assert s1["rescued_by_retry"] == 1

    s2 = compare_v2.summarize_variant_runs("gemma-4-e4b", "v_failed", [rec2], {case["id"]: case})
    assert s2["first_reply_valid"] == 0
    assert s2["needed_retry"] == 1
    assert s2["rescued_by_retry"] == 0


def test_prompt_patch_v0_byte_identical_and_restored() -> None:
    """Fake sees variant text as system message; v0_current matches prompts/one_model.txt; _load_prompt restored."""
    one_model_path = REPO_ROOT / "prompts" / "one_model.txt"
    expected_lf_bytes = one_model_path.read_bytes().replace(b"\r\n", b"\n")

    variants = rpb.discover_variants(extra_dirs=rpb.EXTRA_VARIANT_DIRS)
    v0 = variants[rpb.BASELINE_VARIANT]
    assert v0.content_bytes == expected_lf_bytes
    assert v0.sha256 == hashlib.sha256(expected_lf_bytes).hexdigest()

    custom_text = "CUSTOM SYSTEM PROMPT FOR TEST FIX88\n"
    custom_bytes = custom_text.encode("utf-8")
    custom_var = rpb.VariantSpec(
        name="v_custom_test",
        source="inline",
        content_bytes=custom_bytes,
        sha256=hashlib.sha256(custom_bytes).hexdigest(),
        size_bytes=len(custom_bytes),
    )

    case = rpb.load_cases(subset=["seed-easy-01"])[0]
    seen_systems: list[str] = []
    orig_loader = product_planner._load_prompt

    def spy_factory(c: dict, _r: int):
        oracle = rpb.make_oracle_llm(c)

        def call(messages: list[dict[str, str]]) -> str:
            seen_systems.append(messages[0]["content"])
            return oracle(messages)

        return call, 0.0, None, "as_shipped"

    rec = rpb.run_single_case(case, model_id="gemma-4-e4b", variant=custom_var, rep=1, llm_factory=spy_factory)
    assert rec["score"]["correct"] is True
    assert seen_systems == [custom_text]
    assert product_planner._load_prompt is orig_loader

    # Also verify restoration when an exception happens inside patch_planner_prompt
    with pytest.raises(RuntimeError, match="boom"):
        with rpb.patch_planner_prompt(custom_text):
            assert product_planner._load_prompt("one_model.txt") == custom_text
            raise RuntimeError("boom")
    assert product_planner._load_prompt is orig_loader


def test_shard_split_includes_v0_in_every_shard_and_partitions_others() -> None:
    all_vars = rpb.discover_variants(extra_dirs=rpb.EXTRA_VARIANT_DIRS)
    assert len(all_vars) == 19
    s1 = rpb.select_variants_with_shard(all_vars, ["all"], shard_i=1, shard_n=2)
    s2 = rpb.select_variants_with_shard(all_vars, ["all"], shard_i=2, shard_n=2)
    n1 = [v.name for v in s1]
    n2 = [v.name for v in s2]
    assert n1[0] == rpb.BASELINE_VARIANT
    assert n2[0] == rpb.BASELINE_VARIANT
    others1 = set(n1[1:])
    others2 = set(n2[1:])
    assert others1.isdisjoint(others2)
    assert others1 | others2 == set(all_vars) - {rpb.BASELINE_VARIANT}
    assert abs(len(others1) - len(others2)) <= 1


def test_resume_skip_and_sha_invalidation(tmp_path: Path) -> None:
    cases = rpb.load_cases(subset=["seed-easy-01", "seed-easy-02"])
    v0 = rpb.discover_variants()[rpb.BASELINE_VARIANT]
    out_dir = tmp_path / "results"

    # First run writes runs.jsonl
    rc = rpb.main([
        "--fake-llm", "oracle",
        "--variants", "v0_current",
        "--cases", "seed-easy-01", "seed-easy-02",
        "--out", str(out_dir),
    ])
    assert rc == 0
    pair_dir = out_dir / "gemma-4-e4b" / "v0_current"
    assert rpb.pair_is_complete(pair_dir, cases, 1, v0.sha256) is True
    assert rpb.pair_is_complete(pair_dir, cases, 1, "0" * 64) is False
    assert rpb.pair_is_complete(pair_dir, cases, 2, v0.sha256) is False

    # Second run skips without duplicating lines in runs.jsonl
    before_lines = (pair_dir / "runs.jsonl").read_text(encoding="utf-8").splitlines()
    rc2 = rpb.main([
        "--fake-llm", "oracle",
        "--variants", "v0_current",
        "--cases", "seed-easy-01", "seed-easy-02",
        "--out", str(out_dir),
    ])
    assert rc2 == 0
    after_lines = (pair_dir / "runs.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(after_lines) == len(before_lines) == 2


def test_infra_retry_once_and_infra_exclusion() -> None:
    """Fake raises a server error once -> retried once and succeeds; twice -> infra_error excluded from scores."""
    case = rpb.load_cases(subset=["seed-easy-01"])[0]
    v0 = rpb.discover_variants()[rpb.BASELINE_VARIANT]

    # Raises once, then succeeds
    state_once = {"n": 0}
    retry_callbacks = {"n": 0}

    def flaky_once(c: dict, _r: int):
        oracle = rpb.make_oracle_llm(c)

        def call(messages: list[dict[str, str]]) -> str:
            state_once["n"] += 1
            if state_once["n"] == 1:
                raise ModuleError("front.llm", "timeout", "simulated timeout", {"local": True})
            return oracle(messages)

        return call, 0.0, None, "as_shipped"

    rec_recovered = rpb.run_single_case(
        case,
        model_id="gemma-4-e4b",
        variant=v0,
        rep=1,
        llm_factory=flaky_once,
        infra_retry=True,
        on_infra_retry=lambda: retry_callbacks.__setitem__("n", retry_callbacks["n"] + 1),
    )
    assert retry_callbacks["n"] == 1
    assert rec_recovered["infra_retried"] is True
    assert rec_recovered["final_kind"] == "dag"
    assert rec_recovered["score"]["correct"] is True
    assert rec_recovered["score"]["infra"] is False

    # Raises twice -> recorded as infra_error and excluded from score denominator
    def always_down(_c: dict, _r: int):
        def call(_messages: list[dict[str, str]]) -> str:
            raise ModuleError("front.llm", "http_error", "HTTP 503", {"status": 503, "local": True})

        return call, 0.0, None, "as_shipped"

    rec_down = rpb.run_single_case(
        case,
        model_id="gemma-4-e4b",
        variant=v0,
        rep=1,
        llm_factory=always_down,
        infra_retry=True,
    )
    assert rec_down["infra_retried"] is True
    assert rec_down["final_kind"] == "infra_error"
    assert rec_down["score"]["infra"] is True
    assert rec_down["score"]["failure_type"] == "infra"

    summary = compare_v2.summarize_variant_runs(
        "gemma-4-e4b", "v0_current", [rec_recovered, rec_down], {case["id"]: case}
    )
    assert summary["scored_runs"] == 1
    assert summary["infra_errors"] == 1
    assert summary["correct"] == 1
    assert summary["correct_rate"] == 1.0


def test_compare_v2_fixed_broken_ranking_and_audit(tmp_path: Path) -> None:
    """Synthetic runs verify FIXED/BROKEN vs v0_current, ranking tie-breaks, CSV/MD output, and failure_audit."""
    cases = rpb.load_cases(subset=["seed-easy-01", "seed-easy-02", "seed-hard-01", "seed-easy-05"])
    cases_by_id = {c["id"]: c for c in cases}
    results_dir = tmp_path / "results"

    def make_rec(variant: str, case: dict, ok: bool, ftype: str = "ok", valid: bool = True, retries: int = 0) -> dict:
        if ok:
            exp = case["expected"]
            is_err = exp["action"] == "error"
            return {
                "model": "gemma-4-e4b",
                "variant": variant,
                "prompt_sha256": hashlib.sha256(variant.encode()).hexdigest(),
                "case_id": case["id"],
                "tier": case["tier"],
                "category": case["category"],
                "rep": 1,
                "final_kind": "error" if is_err else "dag",
                "error_code": exp.get("error") if is_err else None,
                "error_details": {"missing": exp.get("missing", "")} if is_err else {},
                "final_nodes": exp.get("nodes") if not is_err else None,
                "resolved_entries": {},
                "planner_turns": 2 if case["lookup"]["required_lookups"] else 1,
                "retries_used": retries,
                "wall_seconds": 3.0,
                "infra_error": None,
                "transcript": (
                    [
                        {"role": "assistant", "content": 'action: lookup\ncalls:\n  - "check_registry(<name_1>)"'},
                        {"role": "user", "content": "<registry>\n<name_1>: <crypto_address_2>\n</registry>"},
                    ]
                    if case["lookup"]["required_lookups"]
                    else []
                ),
            }
        # Failing record
        if ftype == "false_refusal":
            return {
                "model": "gemma-4-e4b",
                "variant": variant,
                "prompt_sha256": hashlib.sha256(variant.encode()).hexdigest(),
                "case_id": case["id"],
                "tier": case["tier"],
                "category": case["category"],
                "rep": 1,
                "final_kind": "error",
                "error_code": "ambiguous_prompt",
                "error_details": {"missing": "unclear"},
                "final_nodes": None,
                "resolved_entries": {},
                "planner_turns": 1,
                "retries_used": 0,
                "wall_seconds": 2.0,
                "infra_error": None,
                "transcript": (
                    [{"role": "assistant", "content": 'action: lookup\ncalls:\n  - "check_registry(<name_1>)"'}]
                    if case["lookup"]["required_lookups"]
                    else []
                ),
            }
        return {
            "model": "gemma-4-e4b",
            "variant": variant,
            "prompt_sha256": hashlib.sha256(variant.encode()).hexdigest(),
            "case_id": case["id"],
            "tier": case["tier"],
            "category": case["category"],
            "rep": 1,
            "final_kind": "exception",
            "error_code": "too_many_turns" if ftype == "too_many_turns" else "plan_failed",
            "error_details": {"errors": ["invalid YAML"]},
            "final_nodes": None,
            "resolved_entries": {},
            "planner_turns": 6 if ftype == "too_many_turns" else 2,
            "retries_used": 1,
            "wall_seconds": 4.0,
            "infra_error": None,
            "transcript": [],
        }

    # v0_current: easy-01 OK, easy-02 FAIL(false_refusal), hard-01 FAIL(too_many_turns), easy-05 OK (2/4)
    # v_better:   easy-01 FAIL(parse), easy-02 OK (FIXED), hard-01 OK (FIXED), easy-05 OK (3/4, 1 BROKEN)
    # v_tie_hard: easy-01 OK, easy-02 FAIL(false_refusal), hard-01 OK, easy-05 FAIL (2/4, but beats v0 on hard tier!)
    runs_by_var = {
        "v0_current": [
            make_rec("v0_current", cases_by_id["seed-easy-01"], True),
            make_rec("v0_current", cases_by_id["seed-easy-02"], False, "false_refusal"),
            make_rec("v0_current", cases_by_id["seed-hard-01"], False, "too_many_turns"),
            make_rec("v0_current", cases_by_id["seed-easy-05"], True),
        ],
        "v_better": [
            make_rec("v_better", cases_by_id["seed-easy-01"], False, "parse"),
            make_rec("v_better", cases_by_id["seed-easy-02"], True, retries=1),
            make_rec("v_better", cases_by_id["seed-hard-01"], True),
            make_rec("v_better", cases_by_id["seed-easy-05"], True),
        ],
        "v_tie_hard": [
            make_rec("v_tie_hard", cases_by_id["seed-easy-01"], True),
            make_rec("v_tie_hard", cases_by_id["seed-easy-02"], False, "false_refusal"),
            make_rec("v_tie_hard", cases_by_id["seed-hard-01"], True),
            make_rec("v_tie_hard", cases_by_id["seed-easy-05"], False, "parse"),
        ],
    }

    for vname, recs in runs_by_var.items():
        vdir = results_dir / "gemma-4-e4b" / vname
        vdir.mkdir(parents=True, exist_ok=True)
        (vdir / "runs.jsonl").write_text(
            "".join(json.dumps(r) + "\n" for r in recs),
            encoding="utf-8",
        )

    md_path, csv_path, meta = compare_v2.compare_results(results_dir, V2_DATASET_DIR / "cases.jsonl")
    assert md_path.is_file() and csv_path.is_file()
    ranked_names = [r["variant"] for r in meta["by_model"]["gemma-4-e4b"]]
    assert ranked_names == ["v_better", "v_tie_hard", "v0_current"]

    fixed, broken = meta["diffs_by_model"]["gemma-4-e4b"]["v_better"]
    assert {x["id"] for x in fixed} == {"seed-easy-02", "seed-hard-01"}
    assert {x["id"] for x in broken} == {"seed-easy-01"}

    md_text = md_path.read_text(encoding="utf-8")
    assert "Cases FIXED and BROKEN vs `v0_current`" in md_text
    assert "**BROKEN**" in md_text
    assert "**FIXED**" in md_text
    assert "Failure Types per Variant" in md_text

    with csv_path.open("r", encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh))
    assert [r["variant"] for r in rows] == ["v_better", "v_tie_hard", "v0_current"]
    assert rows[0]["fixed_vs_v0"] == "2"
    assert rows[0]["broken_vs_v0"] == "1"

    # Audit make + verdict + tally
    rc_make = failure_audit.main(["make", "--results-dir", str(results_dir), "--dataset", str(V2_DATASET_DIR / "cases.jsonl")])
    assert rc_make == 0
    audit_file = results_dir / "failure_audit.jsonl"
    audit_rows = [json.loads(x) for x in audit_file.read_text(encoding="utf-8").splitlines() if x.strip()]
    assert len(audit_rows) == 5
    # Mark one row scorer_wrong and tally
    audit_rows[0]["verdict"] = "scorer_wrong"
    audit_rows[0]["reason"] = "Equivalent plan."
    audit_file.write_text("".join(json.dumps(r) + "\n" for r in audit_rows), encoding="utf-8")
    rc_tally = failure_audit.main(["tally", "--results-dir", str(results_dir), "--dataset", str(V2_DATASET_DIR / "cases.jsonl")])
    assert rc_tally == 0
    assert (results_dir / "FAILURE_AUDIT.md").is_file()
    assert "scorer_wrong" in (results_dir / "FAILURE_AUDIT.md").read_text(encoding="utf-8")


def test_make_package_refuses_planted_secret_and_builds_clean_tree(tmp_path: Path) -> None:
    """make_package refuses a planted fake API key and succeeds on a clean temp tree."""
    fake_repo = tmp_path / "repo"
    (fake_repo / "source" / "src" / "access_layer").mkdir(parents=True)
    (fake_repo / "source" / "src" / "access_layer" / "__init__.py").write_text("# ok\n", encoding="utf-8")
    (fake_repo / "source" / "prompts").mkdir(parents=True)
    (fake_repo / "source" / "prompts" / "one_model.txt").write_text("prompt text\n", encoding="utf-8")
    (fake_repo / "source" / "requirements.txt").write_text("pyyaml\n", encoding="utf-8")
    v2 = fake_repo / "tests" / "bench" / "prompt_variants_performance"
    v2.mkdir(parents=True)
    (v2 / "models.json").write_text('{"models": []}\n', encoding="utf-8")
    (v2 / "results").mkdir()
    (v2 / "results" / "should_exclude.jsonl").write_text("{}\n", encoding="utf-8")
    (fake_repo / ".env").write_text("SECRET=1\n", encoding="utf-8")

    # Clean build succeeds and excludes results/ and .env
    clean_zip = tmp_path / "clean.zip"
    zpath, _sz, count = make_package.build_package(fake_repo, clean_zip)
    assert zpath == clean_zip and count == 4
    with zipfile.ZipFile(clean_zip, "r") as zf:
        names = set(zf.namelist())
    assert "source/src/access_layer/__init__.py" in names
    assert "source/prompts/one_model.txt" in names
    assert all("results/" not in n for n in names)
    assert ".env" not in names

    # Plant a fake Google-style key (constructed dynamically so test file itself never holds a literal key)
    planted = "AIza" + "FakeKeyMaterial0123456789"
    (fake_repo / "source" / "src" / "access_layer" / "leaked.py").write_text(f'KEY = "{planted}"\n', encoding="utf-8")
    bad_zip = tmp_path / "bad.zip"
    with pytest.raises(RuntimeError, match="Secret scan failed"):
        make_package.build_package(fake_repo, bad_zip)
    assert not bad_zip.exists()
