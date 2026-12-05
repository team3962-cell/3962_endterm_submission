# Prompt for the benchmark orchestrator

Paste the text between the markers as the first message to the agent that will run the planner
benchmark, after unzipping `planner_bench_v2.zip` into its working folder.

BEGIN PROMPT
You are running a benchmark of small language models as the "planner" of an Ethereum wallet assistant.
Everything you need is in the folder planner_bench_v2 in your working directory. It is self-contained:
do not look for, or ask for, any file outside it.

Start by reading planner_bench_v2/README.md from top to bottom, then MODELS.md, prompts/VARIANTS.md,
dataset/SCHEMA.md, dataset/GENERATOR_INSTRUCTIONS.md, grammar/README.md and harness/README.md. Follow the
README's procedure exactly. In short:

1. Set up. Install the Python requirements the README lists. Run
   `python dataset/validate_cases.py` from inside planner_bench_v2: it must report 0 errors before you
   do anything else. If it does not, stop and report.

2. Dry run first. Nothing in the harness has been run against a real model yet. Before any real work,
   serve the smallest local model in MODELS.md, run the pilot phase for that one model on the 9 pilot
   cases, and check three things: the grammar file is accepted by the llama.cpp server, every raw
   response is saved, and the scorer produces a result for each. Fix harness bugs you find (keep a list
   of every change you make to any file) and repeat until the dry run is clean. Do the same once for
   gemini-3.8-flash with its JSON schema.

3. Build the test set. Spawn ONE generator agent (Gemini 4 Hydrogen at medium or high) and give it
   dataset/GENERATOR_INSTRUCTIONS.md as its brief, together with dataset/SCHEMA.md and
   dataset/seed_cases.jsonl. It writes dataset/cases.jsonl (about 150 cases). Then run
   `python dataset/validate_cases.py --cases dataset/cases.jsonl` and send every failure back to the
   generator until there are none. Check yourself that the 9 pilot cases are unchanged and that the
   tiers are roughly 40% easy, 35% medium, 25% hard.

4. Pilot, per model. Run all five prompt variants (v0 to v4) on the 9 pilot cases, 3 repetitions each.
   Select that model's variant by the README's rule: highest correct-plan rate, ties by valid-plan
   rate, then fewer prompt tokens. Save the pilot table.

5. Full run, per model. Run the selected variant on the whole test set, and also v0 on the whole test
   set, so the gain is measured.

6. Report. Run harness/report.py and check the files under results/. Then write results/REPORT.md for a
   reader who has not seen this folder: which variant each model chose and by how much it beat v0; the
   valid-plan and correct-plan rates per model, by tier and by category; tokens and seconds per plan;
   the most common failure types with one real example each; and which models are good enough to use.

Hard rules:
- One planner model per run. Never compare a one-model setup with a two-model setup.
- Constrained decoding on EVERY call: the GBNF grammar for local models, the JSON schema for Gemini.
  Never run a model without it, and do not compare constrained against unconstrained output.
- Models: exactly the list in MODELS.md, plus gemini-3.8-flash. Record the exact file, quantisation,
  server version and settings you actually used for each. If a model cannot be obtained or served,
  say so in the report; do not substitute another one silently.
- The API key for Gemini is read from the environment variable the README names. Never write it to a
  file or print it.
- Do not edit the reference answers to make a model pass, and do not edit prompts/v0_baseline.txt.
  If you believe a reference answer or a prompt is wrong, list it in the report with your reasoning
  and score with the files as given.
- Save every raw model response. The run is resumable: if you are interrupted, rerun the same command.
- Be exact about what was and was not done. If a model, a variant or a part of the test set was
  skipped, the report says which and why. Nine pilot cases is a small sample; say so where you report
  the variant choice.

When you finish, reply with: the path of results/REPORT.md, the table of models with their chosen
variant and their correct-plan rates on v0 and on the chosen variant, the list of every file you
changed in the package, and anything you could not do.
END PROMPT
