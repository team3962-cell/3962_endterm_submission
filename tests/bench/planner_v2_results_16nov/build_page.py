"""Build report.html for planner bench v2 (16 Nov 2026) from REPORT.md and summary.csv.

Standard library only; the page opens offline. Run from anywhere:
    python tests/bench/planner_v2_results_16nov/build_page.py
"""
from __future__ import annotations

import csv
import html
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent


def inline(text: str) -> str:
    """Markdown inline syntax to HTML: code, bold, italic, links."""
    codes: list[str] = []

    def keep(m: re.Match) -> str:
        codes.append("<code>" + html.escape(m.group(1)) + "</code>")
        return f"\x00{len(codes) - 1}\x00"

    s = re.sub(r"`([^`]+)`", keep, text)
    s = html.escape(s, quote=False)
    s = re.sub(r"\[([^\]]+)\]\(([^)\s]+)\)", lambda m: f'<a href="{html.escape(m.group(2))}">{m.group(1)}</a>', s)
    s = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", s)
    s = re.sub(r"(?<![\w*])\*(?!\s)(.+?)(?<!\s)\*(?![\w*])", r"<em>\1</em>", s)
    return re.sub(r"\x00(\d+)\x00", lambda m: codes[int(m.group(1))], s)


def md_to_html(md: str) -> str:
    lines = md.splitlines()
    out: list[str] = []
    i = 0
    list_stack: list[tuple[int, str]] = []  # (indent, tag)

    def close_lists(to_indent: int = -1) -> None:
        while list_stack and list_stack[-1][0] > to_indent:
            out.append(f"</li></{list_stack.pop()[1]}>")

    while i < len(lines):
        line = lines[i]
        if line.startswith("```"):
            close_lists()
            block = []
            i += 1
            while i < len(lines) and not lines[i].startswith("```"):
                block.append(lines[i])
                i += 1
            out.append("<pre><code>" + html.escape("\n".join(block)) + "</code></pre>")
            i += 1
            continue
        if line.lstrip().startswith("|"):
            close_lists()
            rows = []
            while i < len(lines) and lines[i].lstrip().startswith("|"):
                rows.append(lines[i].strip())
                i += 1
            cells = [[c.strip() for c in r.strip("|").split("|")] for r in rows]
            body = [r for r in cells if not all(re.fullmatch(r":?-{2,}:?", c or "--") for c in r)]
            t = ['<div class="tw"><table>']
            for n, r in enumerate(body):
                tag = "th" if n == 0 else "td"
                t.append("<tr>" + "".join(f"<{tag}>{inline(c)}</{tag}>" for c in r) + "</tr>")
            t.append("</table></div>")
            out.append("".join(t))
            continue
        m = re.match(r"^(#{1,4})\s+(.*)", line)
        if m:
            close_lists()
            lvl = len(m.group(1))
            out.append(f"<h{lvl}>{inline(m.group(2))}</h{lvl}>")
            i += 1
            continue
        if re.fullmatch(r"\s*---+\s*", line):
            close_lists()
            out.append("<hr>")
            i += 1
            continue
        m = re.match(r"^(\s*)([-*]|\d+\.)\s+(.*)", line)
        if m:
            indent = len(m.group(1))
            tag = "ol" if m.group(2)[0].isdigit() else "ul"
            if list_stack and list_stack[-1][0] == indent:
                out.append("</li><li>")
            elif list_stack and list_stack[-1][0] > indent:
                close_lists(indent)
                out.append("</li><li>")
            else:
                list_stack.append((indent, tag))
                out.append(f"<{tag}><li>")
            out.append(inline(m.group(3)))
            i += 1
            continue
        if not line.strip():
            close_lists()
            i += 1
            continue
        if list_stack and line.startswith(" "):
            out.append(" " + inline(line.strip()))
            i += 1
            continue
        close_lists()
        para = [line.strip()]
        i += 1
        while i < len(lines) and lines[i].strip() and not re.match(r"^(#{1,4}\s|\s*[-*]\s|\s*\d+\.\s|\s*\||```)", lines[i]):
            para.append(lines[i].strip())
            i += 1
        out.append("<p>" + inline(" ".join(para)) + "</p>")
    close_lists()
    return "\n".join(out)


def chart() -> str:
    rows = list(csv.DictReader(open(HERE / "summary.csv", encoding="utf-8")))
    models: dict[str, dict[str, tuple[str, float]]] = {}
    for r in rows:
        if r["role"] == "other" or int(r["cases"]) < 150:
            continue
        d = models.setdefault(r["model_id"], {})
        if r["role"] in ("baseline", "baseline+winner"):
            d["base"] = (r["variant"], float(r["correct_pct"]))
        if r["role"] in ("selected_variant", "baseline+winner"):
            d["sel"] = (r["variant"], float(r["correct_pct"]))
    order = sorted(models, key=lambda m: -max(v[1] for v in models[m].values()))
    out = ['<div class="chart" role="img" aria-label="Correct plans per model, baseline prompt and selected prompt">']
    for m in order:
        d = models[m]
        b, s = d["base"], d["sel"]
        out.append(f'<div class="row"><div class="name">{html.escape(m)}</div><div class="bars">'
                   f'<div class="bar base" style="width:{b[1]}%"><span>{b[1]:.1f}%</span></div>')
        if s[0] != b[0]:
            out.append(f'<div class="bar sel" style="width:{s[1]}%"><span>{s[1]:.1f}% '
                       f'<code>{html.escape(s[0])}</code></span></div>')
        out.append("</div></div>")
    out.append("</div>")
    return "\n".join(out)


CSS = """
:root{--bg:#fbfaf7;--fg:#1f2328;--muted:#5d6670;--line:#d9dde2;--card:#ffffff;--code:#eef1f4;--a:#2f6fb0;--b:#d08a2a;--link:#1d5fa8}
@media (prefers-color-scheme: dark){:root:not([data-theme="light"]){--bg:#16181b;--fg:#e6e8eb;--muted:#9aa3ad;--line:#33383e;--card:#1e2125;--code:#262a2f;--a:#5b9bdc;--b:#e0a24a;--link:#7cb3ec}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--fg);font:15px/1.55 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}
main{max-width:1100px;margin:0 auto;padding:24px 16px 64px}
h1{font-size:26px;margin:8px 0 4px}h2{font-size:20px;margin:32px 0 8px;padding-top:8px;border-top:1px solid var(--line)}
h3{font-size:16px;margin:22px 0 6px}h4{font-size:15px}
a{color:var(--link)}code{background:var(--code);padding:1px 4px;border-radius:4px;font-size:.9em}
pre{background:var(--code);padding:12px;border-radius:6px;overflow:auto;font-size:13px}pre code{background:none;padding:0}
.tw{overflow-x:auto;margin:10px 0}table{border-collapse:collapse;font-size:13px;background:var(--card)}
th,td{border:1px solid var(--line);padding:5px 8px;text-align:left;vertical-align:top}th{background:var(--code)}
.lead{color:var(--muted)}
.card{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:14px 16px;margin:16px 0}
.chart .row{display:flex;gap:10px;align-items:center;margin:6px 0}
.chart .name{width:170px;flex:none;font-size:13px;text-align:right}
.chart .bars{flex:1;min-width:0}
.bar{height:20px;border-radius:3px;margin:2px 0;position:relative;min-width:2px}
.bar span{position:absolute;left:calc(100% + 6px);top:1px;font-size:12px;white-space:nowrap;color:var(--fg)}
.bar.base{background:var(--a)}.bar.sel{background:var(--b)}
.legend span{display:inline-block;width:12px;height:12px;border-radius:2px;margin:0 4px 0 12px;vertical-align:-1px}
@media (max-width:600px){.chart .name{width:110px}}
"""


def main() -> None:
    report = (HERE / "REPORT.md").read_text(encoding="utf-8")
    body = md_to_html(report)
    page = f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Planner Bench v2</title><style>{CSS}</style></head>
<body><main>
<p class="lead">Planner bench v2, 16 Nov 2026: 13 models as single-call planners, 150 cases. Built from
<code>REPORT.md</code> and <code>summary.csv</code> by <code>build_page.py</code>; raw traces in <code>raw/</code>.</p>
<div class="card"><h3 style="margin-top:0">Correct plans (%) on the 150 cases, per model</h3>
<p class="legend"><span style="background:var(--a)"></span>baseline prompt (<code>v0_baseline</code>)
<span style="background:var(--b)"></span>the prompt the 9-case pilot picked, where it differs</p>
{chart()}
<p class="lead">Gemini 3.8 Flash is left out: 17 of its first 18 calls were rate-limited, so it has no 150-case run. zaya1-8b could not be served.</p></div>
{body}
</main></body></html>
"""
    (HERE / "report.html").write_text(page, encoding="utf-8", newline="\n")
    print("wrote", HERE / "report.html", len(page.encode()), "bytes")


if __name__ == "__main__":
    main()
