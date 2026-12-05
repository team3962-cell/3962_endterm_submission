"""Tests for FIX90: product_info(question) in all prompt variants and prompt_variants_performance (fake LLMs only)."""
from __future__ import annotations

import csv
from pathlib import Path
import sys

REPO_ROOT = (Path(__file__).resolve().parents[2] / "source")
VARIANTS_DIR = REPO_ROOT.parent / "tests" / "bench" / "prompt_variants_prompts"
V2_DIR = REPO_ROOT.parent / "tests" / "bench" / "prompt_variants_performance"
V2_DATASET_DIR = V2_DIR / "dataset"
for _p in (str(V2_DIR), str(V2_DATASET_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from access_layer.app.app_info import APP_INFO_ID, MANIFEST_LINE
from access_layer.dag import Node
from access_layer.front.planner import prompt_without_tools
import compare_v2
import run_planner_bench as rpb
import score_v2
import validate_cases


def test_all_18_variants_teach_product_info_without_doc_0() -> None:
    """Every variant teaches product_info with a tool row, has no doc_0/doc_search(<doc_0>, and keeps LF endings."""
    files = sorted(VARIANTS_DIR.glob("*.txt"))
    assert len(files) == 18
    tool_row = "  product_info(question) [read]: question=string"

    for path in files:
        raw = path.read_bytes()
        assert b"\r" not in raw, f"{path.name} must keep LF line endings"
        text = raw.decode("utf-8")
        assert "product_info(" in text, f"{path.name} missing product_info("
        assert tool_row in text, f"{path.name} missing tool row {tool_row!r}"
        assert "doc_search(<doc_0>" not in text, f"{path.name} still tells planner to write doc_search(<doc_0>"
        assert "doc_0" not in text, f"{path.name} still mentions doc_0"

        stripped = prompt_without_tools(text, ["product_info"])
        assert "  product_info(" not in stripped, f"prompt_without_tools failed to strip product_info in {path.name}"
        assert "Turned off by the user in Settings -> Tools" in stripped


def test_v21_and_v22_built_from_new_one_model_plus_checklist() -> None:
    """v21 and v22 contain the exact post-FIX89 prompts/one_model.txt (LF) plus their checklist."""
    one_model = (REPO_ROOT / "prompts" / "one_model.txt").read_bytes().replace(b"\r\n", b"\n").decode("utf-8")

    v21 = (VARIANTS_DIR / "v21_current_plus_final_checklist.txt").read_text(encoding="utf-8")
    assert v21.startswith(one_model.rstrip("\n") + "\n\n# FINAL CHECK (read before every reply)\n")
    assert "\nArgument sources and constraints:" in v21

    v22 = (VARIANTS_DIR / "v22_current_checklist_first.txt").read_text(encoding="utf-8")
    inp_idx = one_model.index("# INPUT")
    head_prefix = one_model[:inp_idx]
    body_suffix = one_model[inp_idx:]
    assert v22.startswith(head_prefix + "# CHECKLIST (read before every reply)\n")
    assert v22.endswith(body_suffix)
    assert "\nArgument sources and constraints:" in v22


def test_build_tagged_and_book_attaches_app_info_and_manifest_line() -> None:
    """Every case sent to the planner carries <doc_0> and MANIFEST_LINE via _with_app_info."""
    case = rpb.load_cases(subset=["app-easy-01"])[0]
    tagged, _book = rpb.build_tagged_and_book(case)
    assert APP_INFO_ID in tagged.attachments
    assert len(tagged.attachments[APP_INFO_ID]) > 500
    assert MANIFEST_LINE in tagged.text

    # Verify the real planner sees MANIFEST_LINE in the user message
    v0 = rpb.discover_variants(extra_dirs=rpb.EXTRA_VARIANT_DIRS)[rpb.BASELINE_VARIANT]
    seen_user_msgs: list[str] = []

    def spy_factory(c: dict, _r: int):
        oracle = rpb.make_oracle_llm(c)

        def call(messages: list[dict[str, str]]) -> str:
            seen_user_msgs.append(messages[1]["content"])
            return oracle(messages)

        return call, 0.0, None, "as_shipped"

    rec = rpb.run_single_case(case, model_id="gemma-4-e4b", variant=v0, rep=1, llm_factory=spy_factory)
    assert rec["score"]["correct"] is True
    assert seen_user_msgs and MANIFEST_LINE in seen_user_msgs[0]


def test_app_questions_dataset_counts_and_validation() -> None:
    """Dataset has 165 cases including 16 app_questions (6 easy, 6 medium, 4 hard) and passes validation."""
    cases = rpb.load_cases()
    assert len(cases) == 165
    app_cases = [c for c in cases if c["category"] == "app_questions"]
    assert len(app_cases) == 16
    assert sum(1 for c in app_cases if c["tier"] == "easy") == 6
    assert sum(1 for c in app_cases if c["tier"] == "medium") == 6
    assert sum(1 for c in app_cases if c["tier"] == "hard") == 4
    assert validate_cases.main(["--cases", str(V2_DATASET_DIR / "cases.jsonl")]) == 0


def test_scorer_equivalence_and_contrast_rejection(tmp_path: Path) -> None:
    """doc_search(<doc_0>, 'text', X) scores identically to product_info(X), is counted in Old doc_0 form, and wrong tools fail."""
    cases = {c["id"]: c for c in rpb.load_cases()}
    v0 = rpb.discover_variants(extra_dirs=rpb.EXTRA_VARIANT_DIRS)[rpb.BASELINE_VARIANT]

    # Graph & behaviour equivalence directly
    n_new = [Node(id="n1", type="tool", call='product_info("connected network")', parents=[])]
    n_old = [Node(id="n1", type="tool", call="doc_search(<doc_0>, 'text', \"which network am I on\")", parents=[])]
    assert score_v2.graphs_isomorphic(n_old, n_new) is True
    assert score_v2.behaviour_equivalent(n_old, n_new)[0] is True

    # End-to-end: product_info vs legacy doc_search(<doc_0>, 'text', ...) on app-hard-02 (mixed product_info + send)
    mixed_case = cases["app-hard-02"]
    rec_new = rpb.run_single_case(
        mixed_case,
        model_id="gemma-4-e4b",
        variant=v0,
        rep=1,
        llm_factory=lambda c, _r: (rpb.make_oracle_llm(c, use_old_doc0=False), 0.0, None, "as_shipped"),
    )
    rec_old = rpb.run_single_case(
        mixed_case,
        model_id="gemma-4-e4b",
        variant=v0,
        rep=1,
        llm_factory=lambda c, _r: (rpb.make_oracle_llm(c, use_old_doc0=True), 0.0, None, "as_shipped"),
    )
    assert rec_new["score"]["valid"] is True and rec_new["score"]["correct"] is True
    assert rec_new["score"]["used_old_doc0_form"] is False
    assert rec_old["score"]["valid"] is True and rec_old["score"]["correct"] is True
    assert rec_old["score"]["used_old_doc0_form"] is True

    # Contrast failures: wrong tool or dropped product_info must NOT pass via behaviour_equivalent
    def _static_dag_llm(yaml_text: str):
        def factory(_c: dict, _r: int):
            return (lambda _msgs: yaml_text), 0.0, None, "as_shipped"
        return factory

    # 1. Answering "what is my ETH balance" with product_info must fail
    rec_wrong_bal = rpb.run_single_case(
        cases["app-easy-06"],
        model_id="gemma-4-e4b",
        variant=v0,
        rep=1,
        llm_factory=_static_dag_llm(
            'action: dag\nthought: "Wrongly use product_info for balance."\nnodes:\n'
            '  - {id: n1, type: tool, call: "product_info(\\"my ETH balance\\")", parents: []}'
        ),
    )
    assert rec_wrong_bal["score"]["valid"] is True
    assert rec_wrong_bal["score"]["correct"] is False

    # 2. Answering user invoice question with product_info instead of doc_search(<doc_1>) must fail
    rec_wrong_inv = rpb.run_single_case(
        cases["app-med-06"],
        model_id="gemma-4-e4b",
        variant=v0,
        rep=1,
        llm_factory=_static_dag_llm(
            'action: dag\nthought: "Wrongly use product_info for user invoice."\nnodes:\n'
            '  - {id: n1, type: tool, call: "product_info(\\"invoice total\\")", parents: []}'
        ),
    )
    assert rec_wrong_inv["score"]["valid"] is True
    assert rec_wrong_inv["score"]["correct"] is False

    # 3. Answering two app questions with only one product_info must fail
    rec_one_q = rpb.run_single_case(
        cases["app-hard-01"],
        model_id="gemma-4-e4b",
        variant=v0,
        rep=1,
        llm_factory=_static_dag_llm(
            'action: dag\nthought: "Only one question answered."\nnodes:\n'
            '  - {id: n1, type: tool, call: "product_info(\\"connected network\\")", parents: []}'
        ),
    )
    assert rec_one_q["score"]["valid"] is True
    assert rec_one_q["score"]["correct"] is False

    # 4. Dropping product_info from mixed product_info + send must fail
    rec_drop_pi = rpb.run_single_case(
        cases["app-hard-02"],
        model_id="gemma-4-e4b",
        variant=v0,
        rep=1,
        llm_factory=_static_dag_llm(
            'action: dag\nthought: "Only send, drop network question."\nnodes:\n'
            '  - {id: n1, type: tool, call: "send(<crypto_address_1>, <amount_1>, <currency_1>)", parents: []}'
        ),
    )
    assert rec_drop_pi["score"]["valid"] is True
    assert rec_drop_pi["score"]["correct"] is False

    # Verify compare_v2 emits "Old doc_0 form" column in Markdown and "old_doc0_form" in CSV
    results_dir = tmp_path / "results"
    (results_dir / "gemma-4-e4b" / "v0_current").mkdir(parents=True)
    import json
    (results_dir / "gemma-4-e4b" / "v0_current" / "runs.jsonl").write_text(
        json.dumps(rec_old) + "\n", encoding="utf-8"
    )
    md_path, csv_path, _ = compare_v2.compare_results(results_dir, V2_DATASET_DIR / "cases.jsonl")
    assert "Old doc_0 form" in md_path.read_text(encoding="utf-8")
    with csv_path.open("r", encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh))
    assert rows[0]["old_doc0_form"] == "1"


def test_both_oracle_passes_score_100_percent() -> None:
    """Both oracle (product_info) and oracle_old_doc0 (legacy doc_search(<doc_0>, 'text', ...)) score 100% on all 165 cases."""
    cases = rpb.load_cases()
    v0 = rpb.discover_variants(extra_dirs=rpb.EXTRA_VARIANT_DIRS)[rpb.BASELINE_VARIANT]

    for use_old in (False, True):
        old_count = 0
        failures: list[str] = []
        for case in cases:
            rec = rpb.run_single_case(
                case,
                model_id="gemma-4-e4b",
                variant=v0,
                rep=1,
                llm_factory=lambda c, _r, _old=use_old: (
                    rpb.make_oracle_llm(c, use_old_doc0=_old),
                    0.0,
                    None,
                    "as_shipped",
                ),
            )
            sc = rec["score"]
            if not sc["valid"] or not sc["correct"] or sc["infra"]:
                failures.append(f"{case['id']} (old={use_old}): {sc['failure_type']} ({sc['failure_detail']})")
            if sc["used_old_doc0_form"]:
                old_count += 1
        assert not failures, "\n".join(failures)
        if use_old:
            assert old_count == 11
        else:
            assert old_count == 0
