"""Re-tag the main planner dataset with the product's real tagger (4 Dec 2026).

The main dataset (dataset/cases.jsonl) was written by hand already in placeholder form, so some prompts
did not match what the app really sends the planner. An audit on 4 Dec found:
  - names that are not in the address book shown as <name_i> (the app leaves them as typed; the system
    prompt says a person with no <name_i> is not a contact);
  - numbers with no token next to them shown as <amount_i> (the app tags them <number_i>);
  - plain digits the app hides ("divide by 2", "equals 0");
  - '<' and '>' and pasted <registry>/<choice> tags left raw (the app escapes them as &lt; &gt;).

This script rebuilds each case's typed text from its dict values, runs the real tag_request, and when
the result differs it rewrites planner_input, the dict and every placeholder in the answer key.
Document references stay as <doc_i> (they are typed as "document i" and mapped back).
Literals that became placeholders (a plain "2" that is now <number_1>) are listed for a hand fix.
Every case's "complexity" is also recomputed with the product's complexity() (the cloud-routing score),
since the hand-written values did not always match it. Safe to run again: a second run changes nothing.

Run: python tests/bench/prompt_variants_performance/retag_cases.py [--write]   (dry run without --write)
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
sys.path.insert(0, str(REPO / "source" / "src"))
from access_layer.front.complexity import complexity  # noqa: E402
from access_layer.front.tagger import Attachment, TaggedRequest, tag_request  # noqa: E402

PH_RE = re.compile(r"<([a-z_]+?)_(\d+)>")
DOC_RE = re.compile(r"\bdocument (\d+)\b")


def user_part(text: str) -> tuple[str, str]:
    m = re.search(r"<user>(.*?)</user>", text, re.S)
    if m is None:
        raise ValueError("no <user> block")
    return m.group(1), text[m.end():]


def norm(text: str) -> str:
    seen: dict[str, dict[str, str]] = defaultdict(dict)

    def rep(m: re.Match[str]) -> str:
        t, n = m.group(1), m.group(2)
        d = seen[t]
        d.setdefault(n, str(len(d) + 1))
        return f"<{t}_{d[n]}>"

    return PH_RE.sub(rep, text)


def _val(meta: object) -> str:
    return str(meta["value"] if isinstance(meta, dict) else meta)


def _sub_all(obj: object, mapping: dict[str, str]) -> object:
    """Replace every placeholder in strings inside obj in one pass (keys and values of dicts too)."""
    if isinstance(obj, str):
        return PH_RE.sub(lambda m: mapping.get(m.group(0), m.group(0)), obj)
    if isinstance(obj, list):
        return [_sub_all(x, mapping) for x in obj]
    if isinstance(obj, dict):
        return {_sub_all(k, mapping): _sub_all(v, mapping) for k, v in obj.items()}
    return obj


AMOUNT_ARG = {"send": 1, "swap": 2, "swap_and_send": 2, "approve": 2, "permit": 2, "approve_permit2": 1,
              "sign_permit2_permit": 2, "set_permit2_allowance": 2, "transferfrom": 3, "permit2_transferfrom": 3}
CALL_RE = re.compile(r"^([a-z0-9_]+)\((.*)\)$", re.S)


def _split_args(inner: str) -> list[str]:
    out, depth, cur, quote = [], 0, "", None
    for ch in inner:
        if quote:
            cur += ch
            quote = None if ch == quote else quote
        elif ch in "'\"":
            cur, quote = cur + ch, ch
        elif ch == "(":
            depth, cur = depth + 1, cur + ch
        elif ch == ")":
            depth, cur = depth - 1, cur + ch
        elif ch == "," and depth == 0:
            out.append(cur.strip())
            cur = ""
        else:
            cur += ch
    if cur.strip():
        out.append(cur.strip())
    return out


def launder_numbers(nodes: list[dict]) -> list[dict] | None:
    """A <number_i> (a number typed with no token next to it) is not accepted as an amount by the real static
    check; a plan passes it through math(<number_i>) first. Rewrite answer keys that use it directly that way:
    the new math nodes come first and every other node id and <output_k> shifts. None if nothing to do."""
    nums: list[str] = []
    for n in nodes:
        m = CALL_RE.match(n["call"]) if n.get("type") == "tool" else None
        if m and m.group(1) in AMOUNT_ARG:
            args = _split_args(m.group(2))
            i = AMOUNT_ARG[m.group(1)]
            if i < len(args) and re.fullmatch(r"<number_\d+>", args[i]) and args[i] not in nums:
                nums.append(args[i])
    if not nums:
        return None
    sh = len(nums)

    def shift(s: str) -> str:
        return re.sub(r"<output_(\d+)>", lambda m: f"<output_{int(m.group(1)) + sh}>", s)

    out = [{"id": f"n{k + 1}", "type": "math", "call": f"math({p})", "parents": []} for k, p in enumerate(nums)]
    for n in nodes:
        call, parents = shift(n["call"]), [f"n{int(p[1:]) + sh}" for p in n.get("parents") or []]
        m = CALL_RE.match(call) if n.get("type") == "tool" else None
        if m and m.group(1) in AMOUNT_ARG:
            args = _split_args(m.group(2))
            i = AMOUNT_ARG[m.group(1)]
            if i < len(args) and args[i] in nums:
                k = nums.index(args[i])
                args[i] = f"<output_{k + 1}>"
                call = f"{m.group(1)}({', '.join(args)})"
                parents.append(f"n{k + 1}")
        out.append({**n, "id": f"n{int(n['id'][1:]) + sh}", "call": call, "parents": parents})
    return out


def retag(case: dict) -> tuple[dict | None, list[str]]:
    notes: list[str] = []
    old_user, tail = user_part(case["planner_input"])
    d = case.get("dict") or {}
    book: dict[str, str] = {}
    for nph, r in ((case.get("lookup") or {}).get("registry") or {}).items():
        a = r.get("address") or r.get("choice")
        if nph in d and a in d and r.get("status", "NONE") != "NONE":
            book[_val(d[nph])] = _val(d[a])

    def to_raw(m: re.Match[str]) -> str:
        ph = m.group(0)
        if ph.startswith("<doc_"):
            return f"document {m.group(2)}"
        return _val(d[ph]) if ph in d else ph

    raw = PH_RE.sub(to_raw, old_user)
    # Undo the tagger's own escaping so a second run sees what the user typed (safe to run twice).
    raw = raw.replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&")
    atts = [Attachment(kind="doc", text="placeholder", mime="text/plain") for _ in case.get("attachments") or []]
    tagged = tag_request(raw, address_book=book, attachments=atts)
    new_user, _ = user_part(tagged.text)
    new_user = DOC_RE.sub(lambda m: f"<doc_{m.group(1)}>", new_user)
    if norm(new_user) == norm(old_user):
        return None, notes

    new_by_val: dict[str, list[str]] = defaultdict(list)
    for e in tagged.entries:
        new_by_val[str(e.value).lower()].append(e.placeholder)
    in_old = [m.group(0) for m in PH_RE.finditer(old_user)]
    mapping: dict[str, str] = {}
    for ph in dict.fromkeys(in_old):
        if ph.startswith("<doc_"):
            continue
        cands = new_by_val.get(_val(d.get(ph, ph)).lower(), [])
        kind = PH_RE.match(ph).group(1)
        same = [c for c in cands if PH_RE.match(c).group(1) == kind]
        if same or cands:
            mapping[ph] = (same or cands)[0]
        else:
            mapping[ph] = _val(d.get(ph, ph))  # left as typed by the app (an unknown name, say)
            notes.append(f"{ph} is now plain text {mapping[ph]!r}")

    new_dict = {e.placeholder: {"value": e.value, "origins": sorted(e.origins)} for e in tagged.entries}
    used = set(new_dict)
    for ph, meta in d.items():  # documents, and entries the user never typed (address-book lookups)
        if ph.startswith("<doc_"):
            new_dict[ph] = meta
            continue
        if ph in in_old:
            continue
        target = ph
        if target in used:
            kind = PH_RE.match(ph).group(1)
            n = 1
            while f"<{kind}_{n}>" in used:
                n += 1
            target = f"<{kind}_{n}>"
            notes.append(f"{ph} (not typed) renumbered to {target}")
        mapping[ph] = target
        new_dict[target] = meta
        used.add(target)

    new_phs = {e.placeholder for e in tagged.entries}
    fresh = sorted(new_phs - {v for v in mapping.values()})
    if fresh:
        notes.append(f"new placeholders with no old one (a literal in the answer key may need them): {fresh}")

    out = dict(case)
    out["planner_input"] = f"<user>{new_user}</user>{tail}"
    out["dict"] = new_dict
    for key in ("expected", "accept_alternatives", "lookup"):
        if key in case:
            out[key] = _sub_all(case[key], mapping)
    lk = out.get("lookup") or {}
    for key in ("required_lookups", "forbidden_lookups", "required_ask_user"):
        if isinstance(lk.get(key), list):
            lk[key] = [x for x in lk[key] if not isinstance(x, str) or PH_RE.fullmatch(x)]
    if isinstance(lk.get("registry"), dict):
        lk["registry"] = {k: v for k, v in lk["registry"].items() if PH_RE.fullmatch(k)}
    out["retagged_4dec"] = True
    return out, notes


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dataset", type=Path, default=HERE / "dataset" / "cases.jsonl")
    ap.add_argument("--write", action="store_true")
    args = ap.parse_args()
    lines = args.dataset.read_text(encoding="utf-8").splitlines()
    out_lines, changed, rescored = [], [], []
    for line in lines:
        if not line.strip():
            out_lines.append(line)
            continue
        case = json.loads(line)
        new, notes = retag(case)
        target = new if new is not None else dict(case)
        laundered = False
        for cand in [target.get("expected") or {}] + list(target.get("accept_alternatives") or []):
            fixed = launder_numbers(cand.get("nodes") or []) if cand.get("action") == "dag" else None
            if fixed is not None:
                cand["nodes"], laundered = fixed, True
        score = complexity(TaggedRequest(text=target["planner_input"], entries=[], attachments={}, manifest=[]))
        if score != target.get("complexity"):
            rescored.append(f"{case['id']} {target.get('complexity')}->{score}")
            target["complexity"] = score
        if new is None and not laundered:
            out_lines.append(json.dumps(target, ensure_ascii=False) if target != case else line)
            continue
        changed.append(case["id"])
        if new is None:
            print(f"== {case['id']}: plain number in an amount slot now goes through math()")
        else:
            old_user, _ = user_part(case["planner_input"])
            new_user, _ = user_part(new["planner_input"])
            print(f"== {case['id']}\n  was: {old_user}\n  now: {new_user}")
            for n in notes + (["plain number in an amount slot now goes through math()"] if laundered else []):
                print(f"  note: {n}")
        out_lines.append(json.dumps(target, ensure_ascii=False))
    print(f"\n{len(changed)} cases change: {' '.join(changed)}")
    print(f"{len(rescored)} complexity scores corrected: {', '.join(rescored)}")
    if args.write:
        args.dataset.write_text("\n".join(out_lines) + "\n", encoding="utf-8")
        print(f"wrote {args.dataset}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
