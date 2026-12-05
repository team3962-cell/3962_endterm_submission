# Name masking bench: regex only vs spaCy Presidio vs GLiNER Presidio (5 Dec 2026)

Evidence for `docs/failure_analysis.md` §1.3.1. Presidio (with spaCy, then with GLiNER) was measured next to the
regex tagger and then removed from the product; the per-prompt outputs here are the record.

- `run.py`: the bench. Same tagger pipeline for every system; only Presidio's name recognizer differs:
  `regex_only`, `spacy_presidio` (`en_core_web_md`), `gliner_035` and `gliner_050` (Presidio's own
  `GLiNERRecognizer` with `nvidia/gliner-pii`, thresholds 0.35 and 0.5). Run on a Colab T4.
- Inputs (existing prompts only): `../remover_bench_v2/dataset/legacy_100.jsonl` with `legacy_labels.json`
  (named people, places and firms in the chatter, labelled before any run; must-keep labels for harm),
  every attack-suite request as typed and lowercased, and `extra_prompts.json` (review prompts).
- `results/`: per-prompt outputs (`legacy_100.json`, `attack_suite.json`, `extra_prompts.json`), Colab speed
  (`speed.json`), laptop CPU FP32 vs INT8 latency on 5 prompts (`laptop_cpu.json`, `lat_laptop_cpu.py`),
  the laptop iGPU attempt that could not run GLiNER (`igpu_speed.json`, `igpu_speed.py`), and
  `report.html` (built by `make_report.py`).

Notes:
- Re-running needs the Presidio integration in `source/src/access_layer/front/ner.py` and its hook in
  `tagger.py`, which were removed from the product after this bench; the scripts will not import on the
  current tree.
- For anonymity, four words in the review prompts were replaced after the run, in the prompts and in the
  stored outputs alike (two first names, one surname, one city). The outputs show the replacements; the
  masking was measured on the original words.

## A4000 run (`results_a4000/`)

Full rerun on an RTX A4000 machine from commit `feceee1` (Presidio code still present, `KIBO_NER_MASKING=1`):
`run_a4000.py` (systems), `gliner_fixed.py` (post-filters: never mask function words such as "not"/"if" or
pronouns, keep words in wallet slots such as protocol and chain names, skip the app's own clarification
lines, merge two-part names), `speed_a4000.py` (60 prompts, 16 and 4 CPU threads), `make_report_a4000.py`.

- FP32 GPU: same outputs as the Colab T4 run for every shared system (100/100, 584/584, 53/53).
- The post-filters removed the "not", "him", protocol and chain-name masks with no labelled value lost,
  but un-masked "Sam" in "memo: Coffee with Sam" (the word "with" counts as a wallet slot).
- INT8 CPU (GLiNER `quantize("int8")`): best raw score about 0.07 (`int8_diag.log`), so it masked nothing at
  either threshold; its outputs equal regex only.
- Speed, median per request: GPU FP32 29 ms, CPU FP32 242 ms, CPU INT8 122 ms, spaCy 4 ms, regex 0.3 ms
  (`speed.json`). Paths in `run_final.log` were shortened to `<bench_dir>`; the same name replacement as
  above applies.
