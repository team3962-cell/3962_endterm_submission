# Planner accuracy by complexity score (variant `v0_current`)

Run 1 of each case; model-server failures left out. The score is the product's own `complexity()`: distinct placeholders in the request plus condition phrases.

| Score | nemotron-3.5-bolt-e4b |
|---|---|
| 0 | 3/5 (60%) |
| 1 | 5/8 (62%) |
| 2 | 11/11 (100%) |
| 3 | 6/9 (67%) |
| 4 | 8/9 (89%) |
| 5 | 4/6 (67%) |
| 6 | 1/1 (100%) |
| 8 | 0/1 (0%) |
| **all** | 38/50 (76%) |

## Natural prompts only

| Score | nemotron-3.5-bolt-e4b |
|---|---|
| 0 | 3/5 (60%) |
| 1 | 5/8 (62%) |
| 2 | 11/11 (100%) |
| 3 | 6/9 (67%) |
| 4 | 8/9 (89%) |
| 5 | 4/6 (67%) |
| 6 | 1/1 (100%) |
| 8 | 0/1 (0%) |

No cloud model in these results, so no threshold sweep: run a cloud model on the same dataset and pass both result folders.

Plots: `complexity_accuracy.png`.
