# Planner accuracy by complexity score (variant `v0_current`)

Run 1 of each case; model-server failures left out. The score is the product's own `complexity()`: distinct placeholders in the request plus condition phrases.

| Score | omnicoder-9b |
|---|---|
| 0 | 13/14 (93%) |
| 1 | 9/9 (100%) |
| 2 | 12/15 (80%) |
| 3 | 28/37 (76%) |
| 4 | 16/20 (80%) |
| 5 | 14/21 (67%) |
| 6 | 8/12 (67%) |
| 7 | 1/7 (14%) |
| 8 | 5/10 (50%) |
| 9 | 1/3 (33%) |
| 10 | 1/3 (33%) |
| 11 | 0/6 (0%) |
| 12 | 0/1 (0%) |
| 13 | 0/3 (0%) |
| 15 | 0/2 (0%) |
| 16 | 0/1 (0%) |
| 17 | 0/1 (0%) |
| **all** | 108/165 (65%) |

## Natural prompts only

| Score | omnicoder-9b |
|---|---|
| 0 | 13/14 (93%) |
| 1 | 5/5 (100%) |
| 2 | 7/8 (88%) |
| 3 | 13/15 (87%) |
| 4 | 3/4 (75%) |
| 5 | 6/6 (100%) |
| 6 | 2/3 (67%) |
| 7 | n/a |
| 8 | 2/2 (100%) |
| 9 | n/a |
| 10 | 1/1 (100%) |
| 11 | n/a |
| 12 | n/a |
| 13 | n/a |
| 15 | n/a |
| 16 | n/a |
| 17 | n/a |

No cloud model in these results, so no threshold sweep: run a cloud model on the same dataset and pass both result folders.

Plots: `complexity_accuracy.png`.
