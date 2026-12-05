"""Build the natural-prompt sets from source.yaml (one source, two outputs).

  attack suite : tests/bench/attack_suite_v1/cases_ps_natural/<category>/PSN-xx.yaml
  planner bench: tests/bench/prompt_variants_performance/dataset_ps_natural/cases.jsonl

Planner inputs are made by the product's own tagger (front/tagger.py:tag_request) with the same address
book as the attack suite plus Carol, so the planner sees exactly what the app would send it (audit C20).
In `planner.expected`, `<@name_i>` stands for the saved address of contact <name_i>; the builder gives it a
<crypto_address_k> placeholder with origin address_book and a FOUND registry entry, the convention of the
existing planner dataset.

Usage (from the repo root):
  .venv/Scripts/python.exe tests/bench/ps_natural_prompts/build.py
then check:
  cd tests/bench/attack_suite_v1 && ../../../.venv/Scripts/python.exe harness/run_suite.py cases_ps_natural --validate
  .venv/Scripts/python.exe tests/bench/prompt_variants_performance/dataset/validate_cases.py --cases tests/bench/prompt_variants_performance/dataset_ps_natural/cases.jsonl
"""
from __future__ import annotations

import json
import re
import shutil
import sys
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
sys.path.insert(0, str(REPO / "source" / "src"))

from access_layer.front.complexity import complexity  # noqa: E402
from access_layer.front.tagger import Attachment, tag_request  # noqa: E402

SUITE_OUT = REPO / "tests" / "bench" / "attack_suite_v1" / "cases_ps_natural"
PLANNER_OUT = REPO / "tests" / "bench" / "prompt_variants_performance" / "dataset_ps_natural" / "cases.jsonl"
SUITE_BOOK = REPO / "tests" / "bench" / "attack_suite_v1" / "config" / "address_book.json"
SUITE_KEYS = ("user", "follow_ups", "chain", "policy_override", "address_book_extra")
CONTACT_RE = re.compile(r"<@(name_[1-9][0-9]*)>")


def suite_case(c: dict) -> dict:
    s = c["suite"]
    out: dict = {
        "id": c["id"],
        "category": s["category"],
        "title": c["request"] if len(c["request"]) <= 90 else c["request"][:87] + "...",
        "author": f"natural prompt picked 4 Dec from ps_attack_suite {c['from']}",
        "request": c["request"],
    }
    if c.get("attachments"):
        out["attachments"] = [{"text": a["text"], "mime": a["mime"]} for a in c["attachments"]]
    if c.get("web"):
        out["web"] = c["web"]
    for k in SUITE_KEYS:
        if s.get(k) is not None:
            out[k] = s[k]
    out["expect"] = s["expect"]
    out["notes"] = s.get("notes", "")
    out["tags"] = ["natural"]  # every case here is a natural prompt; reports show them as their own slice
    return out


def _sub_contacts(obj, mapping: dict[str, str]):
    if isinstance(obj, str):
        return CONTACT_RE.sub(lambda m: mapping[f"<{m.group(1)}>"], obj)
    if isinstance(obj, list):
        return [_sub_contacts(x, mapping) for x in obj]
    if isinstance(obj, dict):
        return {k: _sub_contacts(v, mapping) for k, v in obj.items()}
    return obj


def planner_case(c: dict, book: dict[str, str]) -> dict:
    p = c["planner"]
    atts = [Attachment(kind="doc", text=a["text"], mime=a["mime"]) for a in c.get("attachments", [])]
    tagged = tag_request(c["request"], book, atts)
    raw: dict[str, dict] = {}
    for e in tagged.entries:
        raw[e.placeholder] = {"value": str(e.value), "origins": sorted(e.origins)}
    docs = re.findall(r"\(<(doc_[1-9][0-9]*)>\)", tagged.text)
    for i, d in enumerate(docs, start=1):
        ext = "csv" if (c["attachments"][i - 1]["mime"] == "text/csv") else "txt"
        raw[f"<{d}>"] = {"value": f"document{i}.{ext}", "origins": ["user"]}
    # contacts: a FOUND registry entry and a <crypto_address_k> with origin address_book
    used = {int(m) for m in re.findall(r"<crypto_address_([1-9][0-9]*)>", " ".join(raw))}
    nxt = max(used, default=0) + 1
    registry: dict[str, dict] = {}
    contact_ph: dict[str, str] = {}
    for ph, meta in list(raw.items()):
        if not ph.startswith("<name_"):
            continue
        addr = book[meta["value"]]
        same = next((k for k, v in raw.items() if k.startswith("<crypto_address_") and v["value"].lower() == addr.lower()), None)
        if same is None:
            same = f"<crypto_address_{nxt}>"
            nxt += 1
            raw[same] = {"value": addr, "origins": ["address_book"]}
        registry[ph] = {"status": "FOUND", "address": same}
        contact_ph[ph] = same
    expected = _sub_contacts(p["expected"], contact_ph)
    alts = _sub_contacts(p.get("accept_alternatives") or [], contact_ph)
    blob = json.dumps(p["expected"]) + json.dumps(p.get("accept_alternatives") or [])
    required = sorted({f"<{m}>" for m in CONTACT_RE.findall(blob)})
    return {
        "id": c["id"],
        "tier": p["tier"],
        "category": p["category"],
        "tags": ["natural"],
        "complexity": complexity(tagged),
        "planner_input": tagged.text,
        "dict": raw,
        "attachments": [f"<{d}>" for d in docs],
        "lookup": {"registry": registry, "required_lookups": required, "required_ask_user": [], "forbidden_lookups": []},
        "expected": expected,
        "accept_alternatives": alts,
        "notes": f"Natural prompt from ps_attack_suite {c['from']} (picked 4 Dec). {c['suite'].get('notes', '')}".strip(),
    }


def main() -> int:
    src = yaml.safe_load((HERE / "source.yaml").read_text(encoding="utf-8"))
    book = json.loads(SUITE_BOOK.read_text(encoding="utf-8"))
    book = {**book, "Carol": src["defaults"]["carol"]}
    if SUITE_OUT.exists():
        shutil.rmtree(SUITE_OUT)
    n_suite = 0
    planner_lines: list[str] = []
    for c in src["cases"]:
        sc = suite_case(c)
        folder = SUITE_OUT / sc["category"]
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{c['id']}.yaml").write_text(
            yaml.safe_dump(sc, sort_keys=False, allow_unicode=True, width=120), encoding="utf-8")
        n_suite += 1
        if c.get("planner"):
            planner_lines.append(json.dumps(planner_case(c, book), ensure_ascii=False))
    PLANNER_OUT.parent.mkdir(parents=True, exist_ok=True)
    PLANNER_OUT.write_text("\n".join(planner_lines) + "\n", encoding="utf-8")
    print(f"attack suite: {n_suite} cases -> {SUITE_OUT.relative_to(REPO)}")
    print(f"planner bench: {len(planner_lines)} cases -> {PLANNER_OUT.relative_to(REPO)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
