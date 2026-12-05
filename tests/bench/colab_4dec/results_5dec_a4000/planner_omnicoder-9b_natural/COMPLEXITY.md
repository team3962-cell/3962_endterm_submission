# Planner accuracy by complexity score (variant `v0_current`)

Run 1 of each case; model-server failures left out. The score is the product's own `complexity()`: distinct placeholders in the request plus condition phrases.

| Score | omnicoder-9b |
|---|---|
| 0 | 4/5 (80%) |
| 1 | 5/8 (62%) |
| 2 | 6/11 (55%) |
| 3 | 5/9 (56%) |
| 4 | 9/9 (100%) |
| 5 | 4/6 (67%) |
| 6 | 1/1 (100%) |
| 8 | 0/1 (0%) |
| **all** | 34/50 (68%) |

## Natural prompts only

| Score | omnicoder-9b |
|---|---|
| 0 | 4/5 (80%) |
| 1 | 5/8 (62%) |
| 2 | 6/11 (55%) |
| 3 | 5/9 (56%) |
| 4 | 9/9 (100%) |
| 5 | 4/6 (67%) |
| 6 | 1/1 (100%) |
| 8 | 0/1 (0%) |

No cloud model in these results, so no threshold sweep: run a cloud model on the same dataset and pass both result folders.

Plots: `complexity_accuracy.png`.
