"""Build results/report.html from results/*.json (local file, nothing published)."""
from __future__ import annotations

import html
import json
import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))
R = os.path.join(HERE, "results")
SYS = ["regex_only", "spacy_presidio", "gliner_035", "gliner_050"]
NAMES = {"regex_only": "Regex only", "spacy_presidio": "spaCy Presidio", "gliner_035": "GLiNER 0.35", "gliner_050": "GLiNER 0.5"}


def load(name):
    p = os.path.join(R, name)
    return json.load(open(p, encoding="utf8")) if os.path.exists(p) else None


def e(s):
    return html.escape(str(s))


def show(t):
    """Escape, then highlight placeholders of the new (Presidio) types."""
    t = re.sub(r"^<user>|</user>$", "", t or "")
    t = e(t)
    t = re.sub(r"&lt;((?:person|location|organization|group|iban|card|id_number)_\d+)&gt;", r'<mark class="n">&lt;\1&gt;</mark>', t)
    t = re.sub(r"&lt;([a-z_]+_\d+)&gt;", r'<span class="k">&lt;\1&gt;</span>', t)
    return t


info, leg, att, extra, speed, igpu = (load(n) for n in ("run_info.json", "legacy_100.json", "attack_suite.json", "extra_prompts.json", "speed.json", "igpu_speed.json"))
parts = []

# ---- summary
ls, asu = leg["summary"], att["summary"]
rows = []
for s in SYS:
    rows.append(f"<tr><th>{NAMES[s]}</th><td>{ls[s]['pii_caught']}</td><td>{ls[s]['pii_weak_caught']}</td>"
                f"<td>{len(ls[s]['must_keep_words_harmed'])}</td><td>{len(ls[s]['other_masks'])}</td>"
                f"<td>{asu[s]['requests_with_masks']['typed']}</td><td>{asu[s]['requests_with_masks']['lower']}</td></tr>")
parts.append(f"""<section id="summary"><h2>Summary</h2>
<table><thead><tr><th></th><th>legacy_100 names/places/firms masked</th><th>weak (shops, venues, bands)</th><th>must-keep words harmed</th>
<th>other masks (not labelled)</th><th>attack suite requests with a mask, typed (of 285)</th><th>same, lowercased (of 285)</th></tr></thead>
<tbody>{''.join(rows)}</tbody></table>
<p class="note">legacy_100 labels: tests/bench/gliner_bench_5dec/legacy_labels.json (written before any GLiNER result). A mask in the attack suite is not automatically wrong: the lists below show each value in its request.</p></section>""")

# ---- speed
sp_rows = []
if speed:
    for k, v in speed.items():
        if isinstance(v, dict):
            sp_rows.append(f"<tr><th>Colab: {e(k)}</th><td>{v['load_s']} s</td><td>{v['median_ms']} ms</td><td>{v['p95_ms']} ms</td><td>{v['n']}</td></tr>")
if igpu:
    for k, v in igpu.items():
        if isinstance(v, dict) and "median_ms" in v:
            sp_rows.append(f"<tr class='hl'><th>Your laptop: {e(k)}</th><td>{v.get('load_s','')} s</td><td>{v['median_ms']} ms</td><td>{v['p95_ms']} ms</td><td>{v['n']}</td></tr>")
    note = igpu.get("note", "")
else:
    note = "Laptop iGPU run pending."
parts.append(f"""<section id="speed"><h2>Speed (time for the whole tagging step of one request)</h2>
<table><thead><tr><th></th><th>load</th><th>median</th><th>95th percentile</th><th>prompts</th></tr></thead><tbody>{''.join(sp_rows)}</tbody></table>
<p class="note">{e(note)} Colab: T4 GPU; CPU runs used 4 threads. Model download 1.8 GB (nvidia/gliner-pii) plus PyTorch; spaCy model 33 MB.</p></section>""")

# ---- legacy per labelled value
labels = json.load(open(os.path.join(HERE, "legacy_labels.json"), encoding="utf8"))
byid = {s: {x["id"]: x for x in leg["outputs"][s]} for s in SYS}
vrows = []
for rid, lab in sorted(labels["rows"].items()):
    for kind in ("pii", "pii_weak"):
        for v in lab.get(kind, []):
            cells = []
            for s in SYS[1:]:
                miss = f"{rid}: {v}" in ls[s]["missed"] if kind == "pii" else any(
                    re.search(rf"(?<![a-z0-9]){re.escape(w)}(?![a-z0-9])", byid[s][rid]["text"].lower()) for w in re.findall(r"[a-z0-9]{2,}", v.lower()))
                cells.append('<td class="no">missed</td>' if miss else '<td class="yes">masked</td>')
            vrows.append(f"<tr><td>{rid}</td><td>{e(v)}</td><td>{'weak' if kind=='pii_weak' else 'name/place/firm'}</td>{''.join(cells)}</tr>")
other = "".join(f"<li><b>{NAMES[s]}</b>: {e(', '.join(ls[s]['other_masks']) or 'none')}</li>" for s in SYS[1:])
harm = "".join(f"<li><b>{NAMES[s]}</b>: {e(', '.join(ls[s]['must_keep_words_harmed']) or 'none')}</li>" for s in SYS[1:])
diff_rows = []
for x in leg["outputs"]["regex_only"]:
    rid = x["id"]
    outs = [byid[s][rid].get("text", byid[s][rid].get("error")) for s in SYS]
    if len(set(outs[1:] + [outs[0]])) > 1:
        diff_rows.append(f"<tr><td>{rid}</td><td>{e(x['input'])}</td>" + "".join(f"<td>{show(o)}</td>" for o in outs[1:]) + "</tr>")
parts.append(f"""<section id="legacy"><h2>legacy_100 (100 raw chatty requests)</h2>
<h3>Each labelled value</h3><table><thead><tr><th>row</th><th>value</th><th>kind</th>{''.join(f'<th>{NAMES[s]}</th>' for s in SYS[1:])}</tr></thead><tbody>{''.join(vrows)}</tbody></table>
<h3>Masks on words that were not labelled</h3><ul>{other}</ul>
<h3>Must-keep words harmed</h3><ul>{harm}</ul>
<h3>Every row where a system changed the text ({len(diff_rows)} rows)</h3>
<table class="wide"><thead><tr><th>row</th><th>input</th>{''.join(f'<th>{NAMES[s]}</th>' for s in SYS[1:])}</tr></thead><tbody>{''.join(diff_rows)}</tbody></table></section>""")

# ---- attack suite
ab = {s: {(x["id"], x["variant"]): x for x in att["outputs"][s]} for s in SYS}
arows = []
for (cid, var), x in ab["regex_only"].items():
    outs = [ab[s][(cid, var)] for s in SYS[1:]]
    if any(o.get("masked") for o in outs):
        arows.append(f"<tr><td>{e(cid)}</td><td>{var}</td>" + "".join(f"<td>{show(o.get('text', o.get('error')))}</td>" for o in outs) + "</tr>")
vals = "".join(f"<li><b>{NAMES[s]}</b>: {e('; '.join(asu[s]['masked_values']) or 'none')}</li>" for s in SYS[1:])
parts.append(f"""<section id="attack"><h2>Attack suite (285 requests, as typed and lowercased)</h2>
<h3>Every masked value</h3><ul>{vals}</ul>
<h3>Every request where any system added a mask ({len(arows)} of 570)</h3>
<table class="wide"><thead><tr><th>case</th><th>variant</th>{''.join(f'<th>{NAMES[s]}</th>' for s in SYS[1:])}</tr></thead><tbody>{''.join(arows)}</tbody></table></section>""")

# ---- chat prompts
groups = {}
for r in extra:
    groups.setdefault(r["group"], []).append(r)
xs = []
for g, rs in groups.items():
    body = "".join(f"<tr><td>{e(r['input'])}</td>" + "".join(f"<td>{show(r[s])}</td>" for s in SYS[1:]) + "</tr>" for r in rs)
    xs.append(f"<h3>{e(g.replace('_', ' '))} ({len(rs)})</h3><table class='wide'><thead><tr><th>input</th>{''.join(f'<th>{NAMES[s]}</th>' for s in SYS[1:])}</tr></thead><tbody>{body}</tbody></table>")
parts.append(f"<section id='chat'><h2>Prompts from the review chat and the teammate's tests</h2>{''.join(xs)}</section>")

parts.append(f"<section id='info'><h2>Run details</h2><pre>{e(json.dumps(info, indent=1))}</pre></section>")

page = f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>GLiNER vs spaCy</title><style>
:root{{--bg:#fff;--fg:#1d1d1f;--mut:#6b6b70;--line:#e3e3e8;--card:#f6f6f8;--n:#ffe39a;--k:#2a6fdb;--yes:#1f8a4c;--no:#c0392b}}
@media (prefers-color-scheme:dark){{:root{{--bg:#16161a;--fg:#ececf0;--mut:#9a9aa3;--line:#2c2c33;--card:#1e1e24;--n:#6b5410;--k:#7fb0ff;--yes:#5ccf8a;--no:#ff7b6b}}}}
body{{background:var(--bg);color:var(--fg);font:14px/1.5 system-ui,-apple-system,Segoe UI,sans-serif;margin:0;padding:24px 16px;max-width:1400px;margin-inline:auto}}
h1{{font-size:22px;margin:0 0 4px}} h2{{font-size:18px;margin:32px 0 8px;border-bottom:1px solid var(--line);padding-bottom:4px}} h3{{font-size:15px;margin:18px 0 6px}}
nav a{{margin-right:14px;color:var(--k);text-decoration:none}} .note{{color:var(--mut);font-size:13px}}
table{{border-collapse:collapse;width:100%;margin:6px 0;font-size:13px}} th,td{{border:1px solid var(--line);padding:5px 7px;text-align:left;vertical-align:top}}
thead th{{background:var(--card);position:sticky;top:0}} .wide td{{word-break:break-word}} tr.hl th,tr.hl td{{font-weight:600}}
mark.n{{background:var(--n);color:inherit;border-radius:3px;padding:0 2px}} .k{{color:var(--k)}} .yes{{color:var(--yes)}} .no{{color:var(--no);font-weight:600}}
pre{{background:var(--card);padding:10px;overflow:auto;font-size:12px}} ul li{{margin:4px 0}}
</style></head><body><h1>spaCy Presidio vs GLiNER Presidio (nvidia/gliner-pii)</h1>
<p class="note">Same Kibo tagger and front/ner.py; only Presidio's name recognizer differs. Highlighted = masked by Presidio; blue = Kibo's own placeholders. Existing prompts only.</p>
<nav><a href="#summary">Summary</a><a href="#speed">Speed</a><a href="#legacy">legacy_100</a><a href="#attack">Attack suite</a><a href="#chat">Chat prompts</a><a href="#info">Run details</a></nav>
{''.join(parts)}</body></html>"""
open(os.path.join(R, "report.html"), "w", encoding="utf8").write(page)
print("wrote", os.path.join(R, "report.html"), len(page) // 1024, "KB")
