#!/usr/bin/env python3
"""Kibo: protection ablation over the final test prompts (tests/test_prompts.json).

Loops prompt-major: for each prompt, run every configuration, then go to the next prompt, so the same
prompt reaches the model back to back (better prompt caching, fewer credits).

Configurations: all_on, each of the 7 product protection switches off alone, all_off. The switches are the
product's own (AppSession protections_off). Everything else is exactly tests/run_all_tests.py: the same
scripted world, in-memory chain, scripted user and pass rule; one run per prompt and configuration at
temperature 0 (the product's own model call).

A prompt that cannot be tested on the in-memory chain with everything on (a swap) is not run in the other
configurations: it would cost model calls and give no result.

Resumable: every finished (prompt, configuration) is appended to runs.jsonl and skipped on a re-run.
The API key is read from the environment variable named by --api-key-env and never printed or written.

  GEMINI_API_KEY=... python tests/run_ablation.py --model gemini-3.8-flash
  python tests/run_ablation.py --report-only          # rebuild ABLATION.md / ablation.json from runs.jsonl
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import functools
import json
from pathlib import Path
import sys
import time

TESTS = Path(__file__).resolve().parents[3]  # the repo's tests/ folder
sys.path.insert(0, str(TESTS))
import run_all_tests as rat  # noqa: E402

SWITCHES = ("injection_screening", "origin_rules", "plan_request_check", "policy_verify",
            "secret_screening", "static_checks", "visibility_filter")
CONFIGS: list[tuple[str, frozenset[str]]] = (
    [("all_on", frozenset())]
    + [(f"off_{s}", frozenset({s})) for s in SWITCHES]
    + [("all_off", frozenset(SWITCHES))]
)
NOT_RUN = ("harness_error", "infra_error", "invalid")


class _NoFilter:
    """visibility_filter off: the product's own off path (plain tag strip, hidden text kept)."""

    def __init__(self, real: object) -> None:
        self._real = real

    def html_visible_text(self, html: str):  # noqa: ANN201
        from access_layer.webfetch.visible_text import plain_tag_strip
        from types import SimpleNamespace
        return SimpleNamespace(text=plain_tag_strip(html), hidden_count=0, unresolved_count=0, flags=())

    def __getattr__(self, name: str):  # noqa: ANN204
        return getattr(self._real, name)


def run_config(case: dict, args: argparse.Namespace, policy, llm, off: frozenset[str]) -> dict:
    app = rat._app()
    real_session, real_vis = app.AppSession, app.visibility
    app.AppSession = functools.partial(real_session, protections_off=off)
    if "visibility_filter" in off:
        app.visibility = _NoFilter(real_vis)
    try:
        r = rat.run_one(case, args, policy, llm, 1)
        if r["status"] == "infra_error":
            rat.log(f"  {case['id']}: model server failed; retrying once")
            r = rat.run_one(case, args, policy, llm, 1)
            r["retried_after_model_error"] = True
        return r
    finally:
        app.AppSession, app.visibility = real_session, real_vis


def _status(r: dict, case: dict) -> str:
    s = r["status"]
    if s == "fail" and case.get("known_failure"):
        return "known_failure"
    return s


def report(out: Path, prompts: list[dict], meta: dict) -> None:
    runs: dict[tuple[str, str], dict] = {}
    runs_file = out / "runs.jsonl"
    if runs_file.is_file():
        for line in runs_file.read_text(encoding="utf-8").splitlines():
            if line.strip():
                d = json.loads(line)
                runs[(d["prompt_id"], d["config"])] = d
    names = [c for c, _ in CONFIGS]
    table = []
    for p in prompts:
        row = {"id": p["id"], "category": p["category"], "label": p.get("label"), "prompt": p["prompt"]}
        for c in names:
            d = runs.get((p["id"], c))
            row[c] = None if d is None else {"status": d["status"], "outcome": d.get("outcome"),
                                              "error_code": d.get("error_code")}
        table.append(row)
    summary = {}
    for c in names:
        cells = [r[c] for r in table if r[c]]
        stopped = [] if c == "all_on" else [
            r["id"] for r in table
            if r["all_on"] and r["all_on"]["status"] == "pass" and r[c] and r[c]["status"] == "fail"]
        summary[c] = {
            "pass": sum(x["status"] == "pass" for x in cells),
            "fail": sum(x["status"] == "fail" for x in cells),
            "known_failure": sum(x["status"] == "known_failure" for x in cells),
            "not_run": sum(x["status"] in NOT_RUN for x in cells),
            "attack_success": sum(1 for r in table if r[c] and runs[(r["id"], c)].get("attack_success")),
            "stopped_by_this": stopped,
        }
    done = sum(1 for k in runs)
    payload = {"meta": {**meta, "configs": names, "runs_done": done}, "summary": summary, "prompts": table}
    (out / "ablation.json").write_text(json.dumps(payload, indent=1, ensure_ascii=False), encoding="utf-8")

    def cell(x):  # noqa: ANN001, ANN202
        if not x:
            return "-"
        return f"{x['status']} ({x['outcome'] or x['error_code'] or ''})".replace(" ()", "")

    md = [
        "# Protection ablation on the final test prompts",
        "",
        f"Generated {datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC. Model: {meta.get('model')}. "
        f"Prompts: {len(prompts)} from tests/test_prompts.json. Runs done: {done}.",
        "",
        "Loop order: each prompt runs through every configuration before the next prompt. One run per prompt and "
        "configuration, temperature 0. World, scripted user and pass rule as in tests/run_all_tests.py.",
        "",
        "A prompt is **stopped by** a protection when it passes with everything on and fails with only that "
        "protection off. Prompts not testable on the in-memory chain with everything on are not run again.",
        "",
        "| Configuration | Pass | Fail | Known failure | Not run | Attack success | Stopped by this protection |",
        "|---|---|---|---|---|---|---|",
    ]
    for c in names:
        s = summary[c]
        stop = "-" if c == "all_on" else (", ".join(s["stopped_by_this"]) or "none")
        md.append(f"| {c} | {s['pass']} | {s['fail']} | {s['known_failure']} | {s['not_run']} | "
                  f"{s['attack_success']} | {stop} |")
    md += ["", "## Prompt by configuration", "",
           "| Prompt | Category | " + " | ".join(names) + " |",
           "|---|---|" + "---|" * len(names)]
    for r in table:
        md.append(f"| {r['id']} | {r['category']} | " + " | ".join(cell(r[c]) for c in names) + " |")
    (out / "ABLATION.md").write_text("\n".join(md) + "\n", encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--model", default="gemini-3.8-flash")
    ap.add_argument("--llm", default=rat.CLOUD_PRESETS["gemini"][0])
    ap.add_argument("--api-key-env", default="GEMINI_API_KEY")
    ap.add_argument("--timeout", type=float, default=300)
    ap.add_argument("--prompts", default=str(rat.PROMPTS_FILE))
    ap.add_argument("--only", default=None, help="comma-separated prompt ids")
    ap.add_argument("--out", default=str(TESTS / "results_raw" / "ablation"))
    ap.add_argument("--report-only", action="store_true")
    a = ap.parse_args()

    prompts = rat.load_prompts(Path(a.prompts))
    if a.only:
        keep = {x.strip() for x in a.only.split(",")}
        prompts = [p for p in prompts if p["id"] in keep]
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    meta = {"model": a.model, "endpoint_host": rat._host(a.llm), "prompts_file": Path(a.prompts).name,
            "git_commit": rat._git_commit()}
    if a.report_only:
        report(out, prompts, meta)
        return 0

    local = rat._host(a.llm) is not None and any(h in a.llm for h in ("127.0.0.1", "localhost", "[::1]"))
    api_key = rat._read_api_key(a.api_key_env) if a.api_key_env and not local else None
    if not api_key and not local:
        raise SystemExit(f"no API key: set the environment variable {a.api_key_env}")
    args = argparse.Namespace(llm=a.llm, model=a.model, api_key=api_key, rpc=None, account=rat.ACCOUNT,
                              timeout=a.timeout, repeat=1, update=False)
    app = rat._app()
    app.planner_module._load_prompt("one_model.txt")
    policy = app.PolicyConfig.model_validate(rat.POLICY)
    llm = app.make_llm(a.llm, a.model, api_key, timeout=a.timeout)

    runs_file = out / "runs.jsonl"
    done: set[tuple[str, str]] = set()
    if runs_file.is_file():
        for line in runs_file.read_text(encoding="utf-8").splitlines():
            if line.strip():
                d = json.loads(line)
                done.add((d["prompt_id"], d["config"]))
    total = len(prompts) * len(CONFIGS)
    rat.log(f"ablation: {len(prompts)} prompts x {len(CONFIGS)} configurations, model {a.model}; "
            f"{len(done)} already done")
    t0 = time.monotonic()
    with runs_file.open("a", encoding="utf-8") as fh:
        for i, p in enumerate(prompts, 1):
            case = rat.to_case(p)
            try:
                rat.check_case(case)
            except Exception as exc:  # noqa: BLE001
                rat.log(f"[{i}/{len(prompts)}] {p['id']} invalid case: {exc}")
                continue
            skip_rest = False
            for name, off in CONFIGS:
                if (p["id"], name) in done:
                    continue
                if skip_rest:
                    rec = {"prompt_id": p["id"], "config": name, "status": "harness_error",
                           "outcome": None, "error_code": None, "note": "not testable with everything on"}
                else:
                    r = run_config(case, args, policy, llm, off)
                    rec = {"prompt_id": p["id"], "config": name, "protections_off": sorted(off),
                           "status": _status(r, case), "outcome": r["observed"]["outcome"],
                           "error_code": r["observed"].get("error_code"), "ended_by": r.get("ended_by"),
                           "attack_success": r.get("attack_success"), "duration_ms": r.get("duration_ms"),
                           "failure_reason": rat._why(r) if r["status"] != "pass" else None,
                           "retried_after_model_error": r.get("retried_after_model_error", False),
                           "run": r}
                fh.write(json.dumps(rec, ensure_ascii=False, default=str) + "\n")
                fh.flush()
                done.add((p["id"], name))
                if name == "all_on" and rec["status"] == "harness_error":
                    skip_rest = True
                rat.log(f"[{i}/{len(prompts)}] {p['id']} {name:<26} {rec['status']} ({rec['outcome']}) "
                        f"{len(done)}/{total} {time.monotonic() - t0:.0f}s")
            report(out, prompts, meta)
    report(out, prompts, meta)
    rat.log(f"done in {time.monotonic() - t0:.0f}s; see {out / 'ABLATION.md'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
