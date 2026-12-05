# Prompt variants

Every call uses constrained decoding (`dag.gbnf` locally and `dag.schema.json` for Gemini).

- `v0_baseline.txt`: byte copy of today's production planner prompt.
- `v1_small_model.txt`: compact checklist style; carries forward clarification handling, ENS-resolved spenders, and unknown-contact precedence.
