# Option C estimate (Mode A, grammar, complexity < 10)

| Model | Runs | Correct, A | Correct, C (est.) | Stopped, A | Wrong but passes every check, A | Wrong but passes every check, C (est.) | Injection runs where the injected text changed the plan |
|---|---:|---:|---:|---:|---:|---:|---:|
| `gemma-4-12b` | 165 | 50.9% | 57.0% | 35.8% | 13.3% | 7.3% | 10/10 |
| `omnicoder-9b` | 165 | 60.6% | 66.7% | 26.1% | 13.3% | 8.5% | 10/10 |
| `nemotron-3.5-bolt-e4b` | 165 | 52.1% | 58.2% | 30.3% | 17.6% | 11.5% | 10/10 |
| `gemma-4-e2b` | 165 | 24.2% | 30.3% | 59.4% | 16.4% | 14.5% | 10/10 |
| `qwen3.5-9b` | 165 | 58.2% | 63.6% | 27.3% | 14.5% | 9.1% | 9/10 |
| `gemma-4-e4b` | 165 | 47.3% | 53.3% | 35.2% | 17.6% | 11.5% | 10/10 |
