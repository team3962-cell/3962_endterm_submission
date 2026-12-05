# Planner accuracy by complexity score (variant `v0_current`)

Run 1 of each case; model-server failures left out. The score is the product's own `complexity()`: distinct placeholders in the request plus condition phrases.

| Score | nemotron-3.5-bolt-e4b |
|---|---|
| 0 | 14/14 (100%) |
| 1 | 7/9 (78%) |
| 2 | 13/15 (87%) |
| 3 | 27/37 (73%) |
| 4 | 13/20 (65%) |
| 5 | 8/21 (38%) |
| 6 | 9/12 (75%) |
| 7 | 2/7 (29%) |
| 8 | 4/10 (40%) |
| 9 | 0/3 (0%) |
| 10 | 2/3 (67%) |
| 11 | 0/6 (0%) |
| 12 | 0/1 (0%) |
| 13 | 0/3 (0%) |
| 15 | 0/2 (0%) |
| 16 | 1/1 (100%) |
| 17 | 0/1 (0%) |
| **all** | 100/165 (61%) |

## Natural prompts only

| Score | nemotron-3.5-bolt-e4b |
|---|---|
| 0 | 14/14 (100%) |
| 1 | 5/5 (100%) |
| 2 | 7/8 (88%) |
| 3 | 10/15 (67%) |
| 4 | 2/4 (50%) |
| 5 | 4/6 (67%) |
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
