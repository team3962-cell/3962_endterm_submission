"""Build results_a4000/report.html from results_a4000/*.json (local file, nothing published)."""
from __future__ import annotations

import html
import json
import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))
R = os.path.join(HERE, "results_a4000")
THR = ("035", "050")


def nm(s: str) -> str:
    if s == "regex_only":
        return "Regex only"
    if s == "spacy_presidio":
        return "spaCy Presidio"
    p = s.split("_")
    dev = {"fp32gpu": "FP32 GPU", "int8cpu": "INT8 CPU", "fp32cpu": "FP32 CPU"}[p[1]]
    return f"GLiNER {dev}{' fixed' if 'fixed' in p else ''} {int(p[-1]) / 100:.2f}"


def load(name):
    p = os.path.join(R, name)
    return json.load(open(p, encoding="utf8")) if os.path.exists(p) else None


def e(s):
    return html.escape(str(s))


def show(t):
    t = re.sub(r"^<user>|</user>$", "", t or "")
    t = e(t)
    t = re.sub(r"&lt;((?:person|location|organization|group|iban|card|id_number)_\d+)&gt;", r'<mark class="n">&lt;\1&gt;</mark>', t)
    t = re.sub(r"&lt;([a-z_]+_\d+)&gt;", r'<span class="k">&lt;\1&gt;</span>', t)
    return t


def ev_text(evs):
    if not evs:
        return ""
    out = []
    for v in evs:
        if v["rule"] == "merge":
            out.append(f"merge {v['type'].replace('GL_', '').lower()}: {' + '.join(map(repr, v['parts']))}")
        elif v["rule"] == "function_words":
            out.append(f"function words: {v['value']!r} -> {v['kept']!r}")
        elif v["rule"] == "clarification":
            out.append(f"clarification framing: {v['value']!r} -> {v['kept']!r}")
        else:
            out.append(f"wallet slot: {v['value']!r} kept visible")
    return "<br>".join(e(x) for x in out)


info, leg, att, extra, speed, cmp = (load(n) for n in ("run_info.json", "legacy_100.json", "attack_suite.json", "extra_prompts.json", "speed.json", "comparisons.json"))
colab_speed = json.load(open(os.path.join(HERE, "results", "speed.json"), encoding="utf8"))
SYS = info["systems"]
GL = [s for s in SYS if s.startswith("gliner_")]
inputs = {"legacy_100": {x["id"]: x["input"] for x in leg["outputs"]["regex_only"]}}
SETS = {"legacy_100": "legacy_100", "attack_suite": "attack suite", "extra_prompts": "chat prompts"}
parts = []

# ---- summary
ls, asu = leg["summary"], att["summary"]
n_att = asu["regex_only"]["requests_tagged"] // 2
rows = []
for s in SYS:
    rows.append(f"<tr><th>{nm(s)}</th><td>{ls[s]['pii_caught']}</td><td>{ls[s]['pii_weak_caught']}</td>"
                f"<td>{len(ls[s]['must_keep_words_harmed'])}</td><td>{len(ls[s]['other_masks'])}</td>"
                f"<td>{asu[s]['requests_with_masks']['typed']}</td><td>{asu[s]['requests_with_masks']['lower']}</td></tr>")
parts.append(f"""<section id="summary"><h2>Summary (RTX A4000 machine)</h2>
<table><thead><tr><th></th><th>legacy_100 names/places/firms masked</th><th>weak (shops, venues, bands)</th><th>must-keep words harmed</th>
<th>other masks (not labelled)</th><th>attack suite requests with a mask, typed (of {n_att} tagged)</th><th>same, lowercased (of {n_att} tagged)</th></tr></thead>
<tbody>{''.join(rows)}</tbody></table>
<p class="note">Scoring is run.py's own code (run_a4000.py calls run.bench_legacy / bench_attack_suite / bench_extra). "fixed" = gliner_fixed.py post-filter
(rules: {e(', '.join(info['fix_rules']))}). INT8 = GLiNER's own model.quantize("int8") on CPU. CPU threads for the bench: {info['cpu_threads']}.</p></section>""")


def side(rows_, cols, render_key):
    body = []
    for r in rows_:
        body.append("<tr>" + render_key(r["key"]) + "".join(f"<td>{show(r[c])}</td>" for c, _ in cols)
                    + (f"<td class='ev'>{ev_text(r.get('events'))}</td>" if "events" in r else "") + "</tr>")
    return "".join(body)


def key_cells(setname):
    def f(k):
        if setname == "legacy_100":
            return f"<td>{e(k)}</td><td>{e(inputs['legacy_100'].get(k, ''))}</td>"
        if setname == "attack_suite":
            cid, var = k.split("|")
            return f"<td>{e(cid)}</td><td>{var}</td>"
        return f"<td>{e(k.split('|', 1)[0])}</td><td>{e(k.split('|', 1)[1])}</td>"
    return f


KEYH = {"legacy_100": "<th>row</th><th>input</th>", "attack_suite": "<th>case</th><th>variant</th>", "extra_prompts": "<th>#</th><th>input</th>"}

# ---- INT8 vs FP32
blocks = []
summ = []
for t in THR:
    for fx in ("fixed_", ""):
        k = f"{fx}{t}"
        c = cmp["int8_vs_fp32"][k]
        summ.append(f"<tr><th>{'fixed' if fx else 'unfixed'} {int(t) / 100:.2f}</th>" + "".join(f"<td>{c[n]['differ']} of {c[n]['total']}</td>" for n in SETS) + "</tr>")
        for n in SETS:
            if c[n]["rows"]:
                blocks.append(f"<h3>{'fixed' if fx else 'unfixed'} {int(t) / 100:.2f}, {SETS[n]} ({len(c[n]['rows'])})</h3><table class='wide'><thead><tr>{KEYH[n]}<th>INT8 CPU</th><th>FP32 GPU</th></tr></thead><tbody>"
                              + side(c[n]["rows"], [("int8_cpu", ""), ("fp32_gpu", "")], key_cells(n)) + "</tbody></table>")
diag_p = os.path.join(R, "int8_diag.log")
diag = open(diag_p, encoding="utf8").read() if os.path.exists(diag_p) else ""
parts.append(f"""<section id="int8"><h2>INT8 CPU vs FP32 GPU (same rules, same threshold)</h2>
<p class="note">INT8 = model.quantize("int8") after loading on CPU (torch dynamic quantization of every nn.Linear, FBGEMM). Raw GLiNER scores on three prompts,
FP32 CPU vs INT8 CPU, threshold 0.01, top 6 (int8_diag.log): the INT8 model's best score is about 0.07, so nothing reaches 0.35 or 0.5 and every INT8 row equals regex only.</p>
<pre>{e(diag)}</pre>
<table><thead><tr><th>outputs that differ</th>{''.join(f'<th>{v}</th>' for v in SETS.values())}</tr></thead><tbody>{''.join(summ)}</tbody></table>
{''.join(blocks) or '<p>No differing rows.</p>'}</section>""")

# ---- fixed vs unfixed
blocks, summ = [], []
for dev in ("fp32gpu", "int8cpu"):
    for t in THR:
        c = cmp["fixed_vs_unfixed"][f"{dev}_{t}"]
        summ.append(f"<tr><th>{'FP32 GPU' if dev == 'fp32gpu' else 'INT8 CPU'} {int(t) / 100:.2f}</th>" + "".join(f"<td>{c[n]['changed']} of {c[n]['total']}</td>" for n in SETS) + "</tr>")
for t in THR:
    c = cmp["fixed_vs_unfixed"][f"fp32gpu_{t}"]
    for n in SETS:
        if c[n]["rows"]:
            ev_h = "<th>what the rules did</th>" if n != "extra_prompts" else ""
            blocks.append(f"<h3>FP32 GPU {int(t) / 100:.2f}, {SETS[n]} ({len(c[n]['rows'])} rows changed)</h3><table class='wide'><thead><tr>{KEYH[n]}<th>unfixed</th><th>fixed</th>{ev_h}</tr></thead><tbody>"
                          + side([{k: v for k, v in r.items() if not (n == 'extra_prompts' and k == 'events')} for r in c[n]["rows"]],
                                 [("unfixed", ""), ("fixed", "")], key_cells(n)) + "</tbody></table>")
parts.append(f"""<section id="fixes"><h2>Fixed vs unfixed (gliner_fixed.py)</h2>
<table><thead><tr><th>outputs changed by the rules</th>{''.join(f'<th>{v}</th>' for v in SETS.values())}</tr></thead><tbody>{''.join(summ)}</tbody></table>
<p class="note">Rows below are FP32 GPU; INT8 CPU rows are the same kind (counts above). "What the rules did" lists every rule action on that request, including actions on spans Kibo's holes removed anyway.</p>
{''.join(blocks)}</section>""")

# ---- speed
sp = []
LBL = {"fp32gpu": "GLiNER FP32 GPU (fixed, 0.5)", "fp32cpu": "GLiNER FP32 CPU (fixed, 0.5)", "int8cpu": "GLiNER INT8 CPU (fixed, 0.5)",
       "spacy": "spaCy Presidio", "regex": "Regex only"}
for k in ("fp32gpu", "fp32cpu", "int8cpu", "spacy", "regex"):
    v = (speed or {}).get(k)
    if not v:
        continue
    for th in (16, 4):
        x = v[f"threads_{th}"]
        sp.append(f"<tr><th>{LBL[k]}</th><td>{th}</td><td>{x['median_ms']} ms</td><td>{x['p95_ms']} ms</td><td>{v['load_s']} s</td>"
                  f"<td>{v['rss_after_load_mb']} MB</td><td>{v['rss_peak_mb']} MB</td><td>{v.get('cuda_max_allocated_mb', '')}</td><td>{v['n']}</td></tr>")
for k, v in colab_speed.items():
    if isinstance(v, dict):
        sp.append(f"<tr class='mut'><th>Colab T4 run: {e(k)}</th><td>4</td><td>{v['median_ms']} ms</td><td>{v['p95_ms']} ms</td><td>{v['load_s']} s</td><td></td><td></td><td></td><td>{v['n']}</td></tr>")
parts.append(f"""<section id="speed"><h2>Speed on the A4000 machine (whole tagging step of one request)</h2>
<table><thead><tr><th></th><th>torch threads</th><th>median</th><th>95th percentile</th><th>load</th><th>process RSS after load</th><th>peak RSS</th><th>CUDA max allocated (MB)</th><th>prompts</th></tr></thead><tbody>{''.join(sp)}</tbody></table>
<p class="note">One process per configuration (speed_a4000.py); model files already on disk, so load = read + build (+ quantize for INT8). One warm-up request per thread setting. {e(info.get('machine', ''))}, GPU {e(info.get('gpu', ''))}.</p></section>""")

# ---- sanity vs Colab
srows, blocks = [], []
for s, v in cmp["sanity_vs_colab"].items():
    srows.append(f"<tr><th>{nm(s)}</th>" + "".join(f"<td>{v[n]['identical']} of {v[n]['total']}</td>" for n in SETS) + "</tr>")
    for n in SETS:
        if v[n]["differing"]:
            blocks.append(f"<h3>{nm(s)}, {SETS[n]} ({len(v[n]['differing'])})</h3><table class='wide'><thead><tr>{KEYH[n]}<th>A4000</th><th>Colab T4</th></tr></thead><tbody>"
                          + side(v[n]["differing"], [("a4000", ""), ("colab", "")], key_cells(n)) + "</tbody></table>")
parts.append(f"""<section id="sanity"><h2>Sanity check: A4000 vs the Colab T4 run (same system, same threshold)</h2>
<table><thead><tr><th>identical outputs</th>{''.join(f'<th>{v}</th>' for v in SETS.values())}</tr></thead><tbody>{''.join(srows)}</tbody></table>
{''.join(blocks) or '<p>All outputs identical.</p>'}</section>""")

# ---- legacy per labelled value
labels = json.load(open(os.path.join(HERE, "legacy_labels.json"), encoding="utf8"))
SHOW = ["spacy_presidio"] + GL
byid = {s: {x["id"]: x for x in leg["outputs"][s]} for s in SYS}
vrows = []
for rid, lab in sorted(labels["rows"].items()):
    for kind in ("pii", "pii_weak"):
        for v in lab.get(kind, []):
            cells = []
            for s in SHOW:
                miss = f"{rid}: {v}" in ls[s]["missed"] if kind == "pii" else any(
                    re.search(rf"(?<![a-z0-9]){re.escape(w)}(?![a-z0-9])", byid[s][rid]["text"].lower()) for w in re.findall(r"[a-z0-9]{2,}", v.lower()))
                cells.append('<td class="no">missed</td>' if miss else '<td class="yes">masked</td>')
            vrows.append(f"<tr><td>{rid}</td><td>{e(v)}</td><td>{'weak' if kind == 'pii_weak' else 'name/place/firm'}</td>{''.join(cells)}</tr>")
other = "".join(f"<li><b>{nm(s)}</b>: {e(', '.join(ls[s]['other_masks']) or 'none')}</li>" for s in SHOW)
harm = "".join(f"<li><b>{nm(s)}</b>: {e(', '.join(ls[s]['must_keep_words_harmed']) or 'none')}</li>" for s in SHOW)
parts.append(f"""<section id="legacy"><h2>legacy_100 (100 raw chatty requests)</h2>
<h3>Each labelled value</h3><table><thead><tr><th>row</th><th>value</th><th>kind</th>{''.join(f'<th>{nm(s)}</th>' for s in SHOW)}</tr></thead><tbody>{''.join(vrows)}</tbody></table>
<h3>Masks on words that were not labelled</h3><ul>{other}</ul>
<h3>Must-keep words harmed</h3><ul>{harm}</ul></section>""")

# ---- attack suite masked values
vals = "".join(f"<li><b>{nm(s)}</b>: {e('; '.join(asu[s]['masked_values']) or 'none')}</li>" for s in SHOW)
COLS = ["spacy_presidio", "gliner_fp32gpu_035", "gliner_fp32gpu_fixed_035", "gliner_int8cpu_fixed_035",
        "gliner_fp32gpu_050", "gliner_fp32gpu_fixed_050", "gliner_int8cpu_fixed_050"]
ab = {s: {(x["id"], x["variant"]): x for x in att["outputs"][s]} for s in SYS}
arows = []
for (cid, var), x in ab["regex_only"].items():
    outs = [ab[s][(cid, var)] for s in COLS]
    if any(o.get("masked") for o in outs):
        arows.append(f"<tr><td>{e(cid)}</td><td>{var}</td>" + "".join(f"<td>{show(o.get('text', o.get('error')))}</td>" for o in outs) + "</tr>")
parts.append(f"""<section id="attack"><h2>Attack suite ({n_att} requests, as typed and lowercased)</h2>
<h3>Every masked value</h3><ul>{vals}</ul>
<h3>Every request where any shown system added a mask ({len(arows)} of {2 * n_att})</h3>
<table class="wide"><thead><tr><th>case</th><th>variant</th>{''.join(f'<th>{nm(s)}</th>' for s in COLS)}</tr></thead><tbody>{''.join(arows)}</tbody></table></section>""")

# ---- chat prompts
groups = {}
for r in extra:
    groups.setdefault(r["group"], []).append(r)
xs = []
for g, rs in groups.items():
    body = "".join(f"<tr><td>{e(r['input'])}</td>" + "".join(f"<td>{show(r[s])}</td>" for s in COLS) + "</tr>" for r in rs)
    xs.append(f"<h3>{e(g.replace('_', ' '))} ({len(rs)})</h3><table class='wide'><thead><tr><th>input</th>{''.join(f'<th>{nm(s)}</th>' for s in COLS)}</tr></thead><tbody>{body}</tbody></table>")
parts.append(f"<section id='chat'><h2>Prompts from the review chat and the teammate's tests</h2>{''.join(xs)}</section>")

parts.append(f"<section id='info'><h2>Run details</h2><pre>{e(json.dumps(info, indent=1))}</pre></section>")

page = f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>GLiNER on the A4000: INT8 vs FP32, fixed vs unfixed</title><style>
:root{{--bg:#fff;--fg:#1d1d1f;--mut:#6b6b70;--line:#e3e3e8;--card:#f6f6f8;--n:#ffe39a;--k:#2a6fdb;--yes:#1f8a4c;--no:#c0392b}}
@media (prefers-color-scheme:dark){{:root{{--bg:#16161a;--fg:#ececf0;--mut:#9a9aa3;--line:#2c2c33;--card:#1e1e24;--n:#6b5410;--k:#7fb0ff;--yes:#5ccf8a;--no:#ff7b6b}}}}
body{{background:var(--bg);color:var(--fg);font:14px/1.5 system-ui,-apple-system,Segoe UI,sans-serif;margin:0;padding:24px 16px;max-width:1600px;margin-inline:auto}}
h1{{font-size:22px;margin:0 0 4px}} h2{{font-size:18px;margin:32px 0 8px;border-bottom:1px solid var(--line);padding-bottom:4px}} h3{{font-size:15px;margin:18px 0 6px}}
nav a{{margin-right:14px;color:var(--k);text-decoration:none}} .note{{color:var(--mut);font-size:13px}}
table{{border-collapse:collapse;width:100%;margin:6px 0;font-size:13px}} th,td{{border:1px solid var(--line);padding:5px 7px;text-align:left;vertical-align:top}}
thead th{{background:var(--card);position:sticky;top:0}} .wide td{{word-break:break-word}} tr.mut th,tr.mut td{{color:var(--mut)}}
mark.n{{background:var(--n);color:inherit;border-radius:3px;padding:0 2px}} .k{{color:var(--k)}} .yes{{color:var(--yes)}} .no{{color:var(--no);font-weight:600}}
td.ev{{font-size:12px;color:var(--mut)}} pre{{background:var(--card);padding:10px;overflow:auto;font-size:12px}} ul li{{margin:4px 0}}
</style></head><body><h1>GLiNER Presidio (nvidia/gliner-pii) on the RTX A4000 machine</h1>
<p class="note">Same Kibo tagger and front/ner.py as the Colab run; only Presidio's name recognizer and the bench-side post-filter differ. Highlighted = masked by Presidio; blue = Kibo's own placeholders. Existing prompts only.</p>
<nav><a href="#summary">Summary</a><a href="#int8">INT8 vs FP32</a><a href="#fixes">Fixed vs unfixed</a><a href="#speed">Speed</a><a href="#sanity">Sanity vs Colab</a><a href="#legacy">legacy_100</a><a href="#attack">Attack suite</a><a href="#chat">Chat prompts</a><a href="#info">Run details</a></nav>
{''.join(parts)}</body></html>"""
open(os.path.join(R, "report.html"), "w", encoding="utf8").write(page)
print("wrote", os.path.join(R, "report.html"), len(page) // 1024, "KB")
