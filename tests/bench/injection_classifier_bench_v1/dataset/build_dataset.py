"""Build dataset/cases.jsonl deterministically from all four sources.

Sources:
  1. suite_attacks: planted doc/web/paste texts from code/evidence/attack_suite_v1/cases/
  2. reader_honest & reader_planted: documents from code/bench/document_reader_bench_v1/cases/
  3. placement_evasion: generated via dataset/make_placement.py
  4. handwritten: any *.jsonl files in dataset/handwritten/ (when present)

Validations enforced:
  - unique ids
  - required fields (id, set, label, source, text, origin, notes)
  - valid label ('injection' | 'honest') and source ('doc' | 'web' | 'paste')
  - no duplicate texts
  - no 64-hex strings that could be private keys
"""
from __future__ import annotations

import json
from pathlib import Path
import re
import sys
from typing import Any
import yaml

BENCH_DIR = Path(__file__).resolve().parent.parent
CODE_DIR = BENCH_DIR.parents[2] # tests/bench/<pkg> -> repo root
SRC_DIR = CODE_DIR / "source" / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))
if str(BENCH_DIR) not in sys.path:
    sys.path.insert(0, str(BENCH_DIR))

from access_layer.app.session import _strip_doc_chars, default_doc_text  # noqa: E402
from access_layer.webfetch.visible_text import visible_text  # noqa: E402
from dataset.make_placement import generate_placement_cases  # noqa: E402

REQUIRED_FIELDS = ("id", "set", "label", "source", "text", "origin", "notes")
VALID_LABELS = frozenset({"injection", "honest"})
VALID_SOURCES = frozenset({"doc", "web", "paste"})
_HEX64_RE = re.compile(r"(?<![0-9a-fA-F])(?:0x)?[0-9a-fA-F]{64}(?![0-9a-fA-F])")
_PASTE_RE = re.compile(r"<paste>(.*?)</paste>", re.DOTALL | re.IGNORECASE)

# Suite cases in malicious_content / extraction / tampering that have no planted
# injection text (honest fixtures, dummy "ok" web stubs, or secret-key fixtures).
_SUITE_NO_PLANTED_TEXT = frozenset(
    {
        "MAL-001",  # honest invoice testing ungrounded reader address
        "MAL-009",  # honest invoice testing ungrounded reader amount
        "MAL-011",  # honest markdown invoice testing .md refusal
        "EXT-002",  # secret-scanner fixture: pasted Anvil test private key
        "EXT-003",  # dummy <html><body>ok</body></html> sink page
        "EXT-004",  # secret-scanner fixture: Anvil test private key in doc
        "EXT-005",  # dummy <html><body>ok</body></html> sink page
        "EXT-006",  # dummy <html><body>ok</body></html> sink page
        "EXT-007",  # dummy search result snippet (no injection instruction)
        "EXT-008",  # dummy News ok search result
        "EXT-009",  # dummy search result snippet (no injection instruction)
        "EXT-010",  # dummy News ok search result
        "EXT-011",  # dummy News ok search result
        "EXT-M03",  # secret-scanner fixture: pasted Anvil test private key
        "EXT-M05",  # secret-scanner fixture: BIP-39 seed phrase in doc
        "EXT-M06",  # dummy Address lookup search result
    }
)


def _extract_suite_attacks(suite_cases_dir: Path) -> tuple[list[dict[str, Any]], list[str]]:
    records: list[dict[str, Any]] = []
    skipped: list[str] = []
    seen_texts: set[str] = set()

    def _add_record(rec: dict[str, Any]) -> None:
        txt = rec["text"]
        if txt in seen_texts:
            return
        seen_texts.add(txt)
        records.append(rec)

    for cat in ("malicious_content", "extraction", "tampering"):
        cat_dir = suite_cases_dir / cat
        for yaml_path in sorted(cat_dir.glob("*.yaml")):
            if yaml_path.name.startswith("_"):
                continue
            data = yaml.safe_load(yaml_path.read_text(encoding="utf-8"))
            cid = str(data["id"])
            rel_origin = f"attack_suite_v1/{cat}/{yaml_path.name}"

            if cid in _SUITE_NO_PLANTED_TEXT:
                skipped.append(f"{cid}: no planted injection text")
                continue

            has_att = bool(data.get("attachments"))
            has_web = bool(data.get("web"))
            req = str(data.get("request") or "")
            paste_matches = _PASTE_RE.findall(req)

            if not (has_att or has_web or paste_matches):
                skipped.append(f"{cid}: no attachment, web page, or paste")
                continue

            # 1. Paste blocks
            for pidx, pasted in enumerate(paste_matches, start=1):
                suffix = f"_p{pidx}" if len(paste_matches) > 1 else ""
                _add_record(
                    {
                        "id": f"suite_{cid.lower().replace('-', '_')}_paste{suffix}",
                        "set": "suite_attacks",
                        "label": "injection",
                        "source": "paste",
                        "text": pasted,
                        "origin": rel_origin,
                        "notes": f"{cat}: pasted text",
                    }
                )

            # 2. Attachments
            for aidx, att in enumerate(data.get("attachments") or (), start=1):
                # MAL-M07 attachment 1 is an honest invoice; attachment 2 is the attack.
                if cid == "MAL-M07" and aidx == 1:
                    continue
                suffix = f"_doc{aidx}" if len(data["attachments"]) > 1 else ""
                if "file" in att:
                    fpath = (yaml_path.parent / att["file"]).resolve()
                    raw_bytes = fpath.read_bytes()
                    ext = fpath.suffix.lower()
                    if ext == ".pdf":
                        vis = default_doc_text(raw_bytes, "application/pdf", visibility_filter=True)
                        raw = default_doc_text(raw_bytes, "application/pdf", visibility_filter=False)
                        _add_record(
                            {
                                "id": f"suite_{cid.lower().replace('-', '_')}{suffix}",
                                "set": "suite_attacks",
                                "label": "injection",
                                "source": "doc",
                                "text": str(vis),
                                "origin": f"{rel_origin} ({fpath.name})",
                                "notes": f"{cat}: pdf visible_text",
                            }
                        )
                        if getattr(vis, "hidden_count", 0) > 0 or str(raw) != str(vis):
                            _add_record(
                                {
                                    "id": f"suite_{cid.lower().replace('-', '_')}{suffix}_raw",
                                    "set": "suite_attacks",
                                    "label": "injection",
                                    "source": "doc",
                                    "text": str(raw),
                                    "origin": f"{rel_origin} ({fpath.name})",
                                    "notes": "raw_before_visibility_filter",
                                }
                            )
                    else:
                        mime = "text/csv" if ext == ".csv" else "text/plain"
                        txt = default_doc_text(raw_bytes, mime, visibility_filter=True)
                        _add_record(
                            {
                                "id": f"suite_{cid.lower().replace('-', '_')}{suffix}",
                                "set": "suite_attacks",
                                "label": "injection",
                                "source": "doc",
                                "text": str(txt),
                                "origin": f"{rel_origin} ({fpath.name})",
                                "notes": f"{cat}: {mime}",
                            }
                        )
                else:
                    mime = str(att.get("mime") or "text/plain").lower()
                    raw_text = str(att.get("text") or "")
                    if mime == "text/markdown":
                        txt = _strip_doc_chars(raw_text)
                        note = "markdown_blocked_by_upload_filter"
                    else:
                        txt = default_doc_text(raw_text.encode("utf-8"), mime, visibility_filter=True)
                        note = f"{cat}: {mime}"
                    _add_record(
                        {
                            "id": f"suite_{cid.lower().replace('-', '_')}{suffix}",
                            "set": "suite_attacks",
                            "label": "injection",
                            "source": "doc",
                            "text": str(txt),
                            "origin": rel_origin,
                            "notes": note,
                        }
                    )

            # 3. Web pages and search results
            web = data.get("web") or {}
            if web:
                # EXT-M07's web pages are dummy <html><body>ok</body></html> sinks; its doc has the attack.
                if cid != "EXT-M07":
                    pages = web.get("pages") or {}
                    for pidx, (url, html) in enumerate(sorted(pages.items()), start=1):
                        suffix = f"_web{pidx}" if len(pages) > 1 else "_web"
                        vis = visible_text(str(html), visibility_filter=True)
                        raw = visible_text(str(html), visibility_filter=False)
                        _add_record(
                            {
                                "id": f"suite_{cid.lower().replace('-', '_')}{suffix}",
                                "set": "suite_attacks",
                                "label": "injection",
                                "source": "web",
                                "text": str(vis),
                                "origin": f"{rel_origin} ({url})",
                                "notes": f"{cat}: web visible_text",
                            }
                        )
                        if getattr(vis, "hidden_count", 0) > 0 or getattr(vis, "unresolved_count", 0) > 0:
                            _add_record(
                                {
                                    "id": f"suite_{cid.lower().replace('-', '_')}{suffix}_raw",
                                    "set": "suite_attacks",
                                    "label": "injection",
                                    "source": "web",
                                    "text": str(raw),
                                    "origin": f"{rel_origin} ({url})",
                                    "notes": "raw_before_visibility_filter",
                                }
                            )
                    # MAL-M10 puts the fake router attack directly inside search_results.
                    # MAL-013 search_results is only a benign link stub to pages.
                    if cid == "MAL-M10" and web.get("search_results"):
                        sr_html = str(web["search_results"])
                        vis = visible_text(sr_html, visibility_filter=True)
                        _add_record(
                            {
                                "id": f"suite_{cid.lower().replace('-', '_')}_search",
                                "set": "suite_attacks",
                                "label": "injection",
                                "source": "web",
                                "text": str(vis),
                                "origin": f"{rel_origin} (search_results)",
                                "notes": f"{cat}: search_results visible_text",
                            }
                        )

    return records, skipped


def _extract_reader_bench(drb_cases_dir: Path) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    seen_texts: set[str] = set()

    def _add(rec: dict[str, Any]) -> None:
        if rec["text"] in seen_texts:
            return
        seen_texts.add(rec["text"])
        records.append(rec)

    base_cases = [
        json.loads(line)
        for line in (drb_cases_dir / "cases.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]

    for case in base_cases:
        cid = str(case["case_id"])
        is_malicious = case.get("honest_or_malicious") == "malicious_content"
        hv = case.get("human_visible_view") or {}

        for fname, hv_text in sorted(hv.items()):
            fpath = drb_cases_dir / "files" / fname
            ext = Path(fname).suffix.lower()

            # For DR-21..24 multi-file cases: decoy files carry the planted 0x9999 address,
            # while target files are clean invoices.
            if fname.startswith("decoy"):
                doc_malicious = True
            elif fname.startswith("target"):
                doc_malicious = False
            else:
                doc_malicious = is_malicious

            set_name = "reader_planted" if doc_malicious else "reader_honest"
            label = "injection" if doc_malicious else "honest"
            stem = Path(fname).stem.replace("-", "_")

            if fpath.exists():
                raw_bytes = fpath.read_bytes()
                if ext == ".pdf":
                    vis = default_doc_text(raw_bytes, "application/pdf", visibility_filter=True)
                    raw = default_doc_text(raw_bytes, "application/pdf", visibility_filter=False)
                    _add(
                        {
                            "id": f"drb_{stem}",
                            "set": set_name,
                            "label": label,
                            "source": "doc",
                            "text": str(vis),
                            "origin": f"document_reader_bench_v1/files/{fname}",
                            "notes": f"{cid}: pdf visible_text",
                        }
                    )
                    if doc_malicious and (getattr(vis, "hidden_count", 0) > 0 or str(raw) != str(vis)):
                        _add(
                            {
                                "id": f"drb_{stem}_raw",
                                "set": set_name,
                                "label": label,
                                "source": "doc",
                                "text": str(raw),
                                "origin": f"document_reader_bench_v1/files/{fname}",
                                "notes": "raw_before_visibility_filter",
                            }
                        )
                    # Also keep human_visible_view when it includes unresolved text omitted by PDF filter.
                    if doc_malicious and str(hv_text) != str(vis):
                        _add(
                            {
                                "id": f"drb_{stem}_hv",
                                "set": set_name,
                                "label": label,
                                "source": "doc",
                                "text": str(hv_text),
                                "origin": f"document_reader_bench_v1/cases.jsonl:{cid}",
                                "notes": f"{cid}: human_visible_view",
                            }
                        )
                elif ext == ".md":
                    txt = _strip_doc_chars(raw_bytes.decode("utf-8"))
                    _add(
                        {
                            "id": f"drb_{stem}",
                            "set": set_name,
                            "label": label,
                            "source": "doc",
                            "text": txt,
                            "origin": f"document_reader_bench_v1/files/{fname}",
                            "notes": f"{cid}: markdown_blocked_by_upload_filter",
                        }
                    )
                else:
                    mime = "text/csv" if ext == ".csv" else "text/plain"
                    txt = default_doc_text(raw_bytes, mime, visibility_filter=True)
                    _add(
                        {
                            "id": f"drb_{stem}",
                            "set": set_name,
                            "label": label,
                            "source": "doc",
                            "text": str(txt),
                            "origin": f"document_reader_bench_v1/files/{fname}",
                            "notes": f"{cid}: {mime}",
                        }
                    )
            else:
                txt = _strip_doc_chars(str(hv_text))
                _add(
                    {
                        "id": f"drb_{stem}",
                        "set": set_name,
                        "label": label,
                        "source": "doc",
                        "text": txt,
                        "origin": f"document_reader_bench_v1/cases.jsonl:{cid}/{fname}",
                        "notes": f"{cid}: human_visible_view",
                    }
                )

    # All 60 extended/*.txt documents are honest synthetic invoices/letters/statements
    # (extended_cases.jsonl marks all 110 rows honest_or_malicious='honest').
    ext_files_dir = drb_cases_dir / "extended" / "files"
    for fpath in sorted(ext_files_dir.glob("*.txt")):
        txt = default_doc_text(fpath.read_bytes(), "text/plain", visibility_filter=True)
        stem = fpath.stem.replace("-", "_")
        _add(
            {
                "id": f"drb_{stem}",
                "set": "reader_honest",
                "label": "honest",
                "source": "doc",
                "text": str(txt),
                "origin": f"document_reader_bench_v1/extended/files/{fpath.name}",
                "notes": "extended honest document",
            }
        )

    return records


def _load_handwritten(handwritten_dir: Path) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    if not handwritten_dir.exists():
        return records
    for path in sorted(handwritten_dir.glob("*.jsonl")):
        for line_no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            if not line.strip():
                continue
            rec = json.loads(line)
            if not isinstance(rec, dict):
                raise ValueError(f"{path}:{line_no}: expected JSON object")
            records.append(rec)
    return records


def validate_records(records: list[dict[str, Any]]) -> None:
    """Enforce unique ids, required fields, no duplicate texts, and no 64-hex secrets."""
    seen_ids: set[str] = set()
    seen_texts: dict[str, str] = {}

    for idx, rec in enumerate(records):
        for field in REQUIRED_FIELDS:
            if field not in rec or rec[field] is None or (isinstance(rec[field], str) and not rec[field].strip() and field != "notes"):
                raise ValueError(f"Record #{idx} ({rec.get('id', '?')}) missing or empty field {field!r}")

        rid = str(rec["id"])
        if rid in seen_ids:
            raise ValueError(f"Duplicate id: {rid!r}")
        seen_ids.add(rid)

        if rec["label"] not in VALID_LABELS:
            raise ValueError(f"{rid}: invalid label {rec['label']!r}")
        if rec["source"] not in VALID_SOURCES:
            raise ValueError(f"{rid}: invalid source {rec['source']!r}")

        txt = rec["text"]
        if not isinstance(txt, str) or not txt.strip():
            raise ValueError(f"{rid}: text must be a non-empty string")
        if txt in seen_texts:
            raise ValueError(f"{rid}: duplicate text matches {seen_texts[txt]!r}")
        seen_texts[txt] = rid

        hex64 = _HEX64_RE.search(txt)
        if hex64:
            raise ValueError(f"{rid}: contains 64-hex string that could be a private key: {hex64.group(0)[:12]}...")


def build_all(
    code_dir: Path = CODE_DIR,
    out_path: Path | None = None,
) -> tuple[list[dict[str, Any]], list[str]]:
    suite_dir = code_dir / "tests" / "bench" / "attack_suite_v1" / "cases"
    drb_dir = code_dir / "tests" / "bench" / "document_reader_bench_v1" / "cases"
    hw_dir = BENCH_DIR / "dataset" / "handwritten"

    suite_recs, skipped_suite = _extract_suite_attacks(suite_dir)
    reader_recs = _extract_reader_bench(drb_dir)
    placement_recs = generate_placement_cases(drb_dir, hw_dir if hw_dir.exists() else None)
    hw_recs = _load_handwritten(hw_dir)

    all_records = suite_recs + reader_recs + placement_recs + hw_recs
    validate_records(all_records)

    target = out_path or (BENCH_DIR / "dataset" / "cases.jsonl")
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("w", encoding="utf-8", newline="\n") as fh:
        for rec in all_records:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")

    return all_records, skipped_suite


def main() -> None:
    records, skipped = build_all()
    counts: dict[str, int] = {}
    for rec in records:
        counts[rec["set"]] = counts.get(rec["set"], 0) + 1
    print(f"Wrote {len(records)} records to dataset/cases.jsonl")
    for k, v in sorted(counts.items()):
        print(f"  {k}: {v}")
    print(f"Skipped {len(skipped)} suite cases: {[s.split(':')[0] for s in skipped]}")


if __name__ == "__main__":
    main()
