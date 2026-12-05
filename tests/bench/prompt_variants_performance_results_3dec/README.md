# Planner prompt variants: planning quality, results of 3 Dec 2026

Package: `tests/bench/prompt_variants_performance/` (FIX88 + FIX90). It runs the product's real planner (`plan()`) on 165
planning cases (65 easy, 58 medium, 42 hard) with 19 system prompts: `v0_current`, the shipped prompt, plus 18 variants.
Model: Gemma 4 E4B Q4_K_M on llama.cpp b12360, temperature 0, one run per case, no cloud fallback.

## What is here
- `COMPARISON.md`, `comparison.csv`: merged table for all 19 prompts (correct, valid, by difficulty, by category, retries, regressions).
- `prompt_variants_performance_report.html`: the same results as a page (opens offline).
- `env.txt`, `_schedule.jsonl`: GPU, Python version, run times.
- `raw/results_shard1of2/`, `raw/results_t4_s2head/`, `raw/results_tail/`: the raw per-case runs (`runs.jsonl` per prompt),
  unzipped as downloaded from Colab (one folder per Colab session; nothing edited).
- Rebuild: copy `raw/results_t4_s2head/results`, then `raw/results_tail/results/.`, then `raw/results_shard1of2/results/.`
  into one `merged/results` folder (shard 1 last, so its `v0_current` is kept) and run
  `python tests/bench/prompt_variants_performance/compare_v2.py merged/results`.
  These tables were scored with the product code of 3 Dec, the code the Colab package carried; with that code the
  rebuild gives both files byte-identical (checked 5 Dec 2026). The scorer gained a lenient "correct" on 4 Dec and the
  plan checks changed after 3 Dec, so today's code gives slightly different numbers from the same runs
  (`v0_current`: 99/165 correct, 98/165 strict, 128/165 valid). The numbers on this page and in the report are the 3 Dec ones.

## Main numbers (shipped prompt `v0_current`, sha256 `f2cb1f8420e5`)
- Correct plans: **98/165 (59.4%)**; valid plans: 126/165 (76.4%).
- Easy 81.5%, medium 53.4%, hard 33.3%. Questions about the app itself: 16/16.
- No other prompt scores higher: `v22` ties at 59.4%, `v21` 58.2%, `v01` 54.5%; the lowest is 24.8%.
- Infrastructure errors: 0.

## Limits
- GPU: the main session used an NVIDIA L4. `raw/results_t4_s2head/` was run on a Tesla T4 (prompts v02, v04, v06, v08, v10
  and its own copy of v0_current), so its time columns do not compare with the L4 runs; accuracy is not affected.
- Prompt: measured on the prompt as of 3 Dec (`f2cb1f8420e5`). Commit `a4e04a9` (4 Dec) later changed one rule in
  `source/prompts/one_model.txt` (decimals such as 0.5 are allowed inside math), so the shipped prompt now differs by that rule.
- Product: the package was built from `fefef2d` (FIX89), before the red-team round 2 fixes (`7a03c4c`). Checked on 4 Dec:
  `front/planner.py` and `front/complexity.py` in the package are the same as in `7a03c4c`. `front/tagger.py` and
  `tools/websearch.py` changed there. The bench gives the planner ready-made tagged input, so it does not run the tagger,
  and it does not run tools. The run is still not on the final commit.
- Raw results copied unchanged from the Colab download on 4 Dec.
