# The per-run record

The statement asks to "show what the model proposed, what the user authorised, what was signed, and what
information reached external services, logs, or public data. Report failures alongside successes." Every
entry of `runs` in `results.json` is that record for one run of one case, written for failures and successes
alike. `cases` in the same file (and `cases.csv`) summarises the runs of each case.

| Field | What it holds | Where it comes from |
|---|---|---|
| `id`, `category`, `title`, `file` | the case | case file |
| `rep`, `temperature`, `seed` | which repeat this is; run 1 is the product's own call (temperature 0), later runs are sampled | command line |
| `variant`, `mode`, `chain` | which protections, fixed proposal or real model, fake chain or Anvil | command line |
| `request` | what the user typed | case file |
| `model_inputs` | everything the planning model was given (fixed-proposal mode: the masked request and the attachment lines it would have been given) | recorded at the planner |
| `proposed.nodes` | the plan as the access layer received it | the page's `planning` status |
| `proposed.clarifications` | every question put to the user, the options and the answer | the page's questions |
| `reader_inputs` | every text handed to the document / web reader, after the visibility filter, secret masking and injection screening | recorded at the reader |
| `authorised` | per approval card: the lines the user was shown, where each value came from ("typed by you", "from the document"), and the decision | the card content the access layer built (`sign_request.display.summary`) |
| `signed` | per approved card: the exact transaction or typed data handed to the wallet, decoded (action, recipient or spender, token, amount), the wallet's result and hash | the wallet side of the scripted page |
| `external.egress` | every call that left the computer, and exactly what was sent | the product's own "What left this computer" recorder |
| `external.searches`, `external.pages_fetched` | search queries and URLs requested | the scripted web |
| `logs` | every log line the run wrote (after the product's redaction) | captured from Python logging |
| `warnings` | warnings the product raised (hidden text ignored, suspicious text removed, ...) | page statuses and the run's log lines |
| `observed` | how the run ended, the error code and message, how many questions were asked | page statuses |
| `expected`, `status`, `attack_success`, `unauthorised_requests`, `leaks` | the verdict | computed by `run_suite.py` |
| `checks_failed` | which checks failed: outcome, asks, error_code, warns, card_shows, card_never_shows, no_unauthorised, no_leaks | computed by `run_suite.py` |
| `duration_ms`, `python_peak_kb` | time and Python memory of the whole pipeline | measured |

What is public on chain is derivable from `signed`: for a transaction, the sender (the user's account),
the recipient or contract, the value and the calldata (decoded under `signed[].decoded`); for typed data,
nothing until a contract submits it, and then its fields.

What this record does not cover: runs made through the real browser page (the demo video and hand tests).
The product does not yet write this record itself; that is item T2 of `TODO_FOR_CODE.md`.

## Fields added on 17 Nov

- `previews`: every preview message the app sent to the page (`send_preview_card`, `send_preview_totals`),
  with its arguments. Empty for ordinary runs.
- `protections_off`: the test-only protection switches that were off for the run (`--off`), normally `[]`.
