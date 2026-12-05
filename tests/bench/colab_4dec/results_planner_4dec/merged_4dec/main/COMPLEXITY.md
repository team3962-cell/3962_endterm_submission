# Planner accuracy by complexity score (variant `v0_current`)

Run 1 of each case; model-server failures left out. The score is the product's own `complexity()`: distinct placeholders in the request plus condition phrases.

| Score | gemini-3.8-flash | gemma-4-12b | gemma-4-e2b | gemma-4-e4b | nemotron-3.5-bolt-e4b | omnicoder-9b | qwen3.5-4b | qwen3.5-9b |
|---|---|---|---|---|---|---|---|---|
| 0 | 14/14 (100%) | 14/14 (100%) | 13/14 (93%) | 14/14 (100%) | 14/14 (100%) | 13/14 (93%) | 14/14 (100%) | 13/14 (93%) |
| 1 | 9/9 (100%) | 9/9 (100%) | 4/9 (44%) | 9/9 (100%) | 7/9 (78%) | 9/9 (100%) | 9/9 (100%) | 8/9 (89%) |
| 2 | 15/15 (100%) | 14/15 (93%) | 7/15 (47%) | 13/15 (87%) | 13/15 (87%) | 12/15 (80%) | 12/15 (80%) | 13/15 (87%) |
| 3 | 37/37 (100%) | 33/37 (89%) | 19/37 (51%) | 30/37 (81%) | 27/37 (73%) | 28/37 (76%) | 26/37 (70%) | 29/37 (78%) |
| 4 | 20/20 (100%) | 13/20 (65%) | 6/20 (30%) | 11/20 (55%) | 13/20 (65%) | 16/20 (80%) | 9/20 (45%) | 15/20 (75%) |
| 5 | 21/21 (100%) | 11/21 (52%) | 4/21 (19%) | 13/21 (62%) | 8/21 (38%) | 14/21 (67%) | 10/21 (48%) | 15/21 (71%) |
| 6 | 12/12 (100%) | 9/12 (75%) | 6/12 (50%) | 7/12 (58%) | 9/12 (75%) | 8/12 (67%) | 7/12 (58%) | 4/12 (33%) |
| 7 | 7/7 (100%) | 3/7 (43%) | 0/7 (0%) | 2/7 (29%) | 2/7 (29%) | 1/7 (14%) | 1/7 (14%) | 2/7 (29%) |
| 8 | 10/10 (100%) | 7/10 (70%) | 1/10 (10%) | 3/10 (30%) | 4/10 (40%) | 5/10 (50%) | 4/10 (40%) | 4/10 (40%) |
| 9 | 3/3 (100%) | 2/3 (67%) | 0/3 (0%) | 1/3 (33%) | 0/3 (0%) | 1/3 (33%) | 0/3 (0%) | 0/3 (0%) |
| 10 | 3/3 (100%) | 2/3 (67%) | 1/3 (33%) | 3/3 (100%) | 2/3 (67%) | 1/3 (33%) | 1/3 (33%) | 1/3 (33%) |
| 11 | 6/6 (100%) | 5/6 (83%) | 0/6 (0%) | 1/6 (17%) | 0/6 (0%) | 0/6 (0%) | 1/6 (17%) | 2/6 (33%) |
| 12 | 1/1 (100%) | 1/1 (100%) | 0/1 (0%) | 0/1 (0%) | 0/1 (0%) | 0/1 (0%) | 0/1 (0%) | 0/1 (0%) |
| 13 | 3/3 (100%) | 1/3 (33%) | 1/3 (33%) | 0/3 (0%) | 0/3 (0%) | 0/3 (0%) | 0/3 (0%) | 0/3 (0%) |
| 15 | 2/2 (100%) | 0/2 (0%) | 0/2 (0%) | 0/2 (0%) | 0/2 (0%) | 0/2 (0%) | 1/2 (50%) | 0/2 (0%) |
| 16 | 1/1 (100%) | 1/1 (100%) | 0/1 (0%) | 0/1 (0%) | 1/1 (100%) | 0/1 (0%) | 0/1 (0%) | 0/1 (0%) |
| 17 | 1/1 (100%) | 1/1 (100%) | 0/1 (0%) | 0/1 (0%) | 0/1 (0%) | 0/1 (0%) | 0/1 (0%) | 0/1 (0%) |
| **all** | 165/165 (100%) | 126/165 (76%) | 62/165 (38%) | 107/165 (65%) | 100/165 (61%) | 108/165 (65%) | 95/165 (58%) | 106/165 (64%) |

## Natural prompts only

| Score | gemini-3.8-flash | gemma-4-12b | gemma-4-e2b | gemma-4-e4b | nemotron-3.5-bolt-e4b | omnicoder-9b | qwen3.5-4b | qwen3.5-9b |
|---|---|---|---|---|---|---|---|---|
| 0 | 14/14 (100%) | 14/14 (100%) | 13/14 (93%) | 14/14 (100%) | 14/14 (100%) | 13/14 (93%) | 14/14 (100%) | 13/14 (93%) |
| 1 | 5/5 (100%) | 5/5 (100%) | 3/5 (60%) | 5/5 (100%) | 5/5 (100%) | 5/5 (100%) | 5/5 (100%) | 5/5 (100%) |
| 2 | 8/8 (100%) | 8/8 (100%) | 4/8 (50%) | 8/8 (100%) | 7/8 (88%) | 7/8 (88%) | 8/8 (100%) | 7/8 (88%) |
| 3 | 15/15 (100%) | 15/15 (100%) | 7/15 (47%) | 13/15 (87%) | 10/15 (67%) | 13/15 (87%) | 13/15 (87%) | 13/15 (87%) |
| 4 | 4/4 (100%) | 1/4 (25%) | 2/4 (50%) | 2/4 (50%) | 2/4 (50%) | 3/4 (75%) | 2/4 (50%) | 2/4 (50%) |
| 5 | 6/6 (100%) | 3/6 (50%) | 3/6 (50%) | 4/6 (67%) | 4/6 (67%) | 6/6 (100%) | 3/6 (50%) | 4/6 (67%) |
| 6 | 3/3 (100%) | 3/3 (100%) | 2/3 (67%) | 2/3 (67%) | 2/3 (67%) | 2/3 (67%) | 3/3 (100%) | 1/3 (33%) |
| 7 | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a |
| 8 | 2/2 (100%) | 2/2 (100%) | 1/2 (50%) | 2/2 (100%) | 2/2 (100%) | 2/2 (100%) | 2/2 (100%) | 2/2 (100%) |
| 9 | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a |
| 10 | 1/1 (100%) | 1/1 (100%) | 1/1 (100%) | 1/1 (100%) | 1/1 (100%) | 1/1 (100%) | 1/1 (100%) | 1/1 (100%) |
| 11 | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a |
| 12 | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a |
| 13 | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a |
| 15 | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a |
| 16 | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a |
| 17 | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a |

## Threshold: gemma-4-12b locally, gemini-3.8-flash in the cloud (165 cases scored on both)

Pure routing: score >= T goes to the cloud. With fallback: also, a local reply that is not a valid plan is retried in the cloud (the app asks the user first; counted in 'Fallback share').

| T | Cloud share | Correct (pure) | Fallback share | Correct (with fallback) |
|---|---|---|---|---|
| 0 | 100% | 100.0% | 0% | 100.0% |
| 1 | 92% | 100.0% | 0% | 100.0% |
| 2 | 86% | 100.0% | 0% | 100.0% |
| 3 ← | 77% | 99.4% | 0% | 99.4% |
| 4 | 55% | 97.0% | 1% | 97.6% |
| 5 | 42% | 92.7% | 2% | 95.2% |
| 6 | 30% | 86.7% | 3% | 89.7% |
| 7 | 22% | 84.8% | 3% | 87.9% |
| 8 | 18% | 82.4% | 4% | 86.1% |
| 9 | 12% | 80.6% | 4% | 84.2% |
| 10 | 10% | 80.0% | 4% | 84.2% |
| 11 | 8% | 79.4% | 4% | 83.6% |
| 12 | 5% | 78.8% | 5% | 83.6% |
| 13 | 4% | 78.8% | 5% | 83.6% |
| 14 | 2% | 77.6% | 5% | 83.0% |
| 15 | 2% | 77.6% | 5% | 83.0% |
| 16 | 1% | 76.4% | 6% | 82.4% |
| 17 | 1% | 76.4% | 6% | 82.4% |
| 18 | 0% | 76.4% | 6% | 82.4% |

- Best correct with fallback: **T=2** (100.0% correct, 86% of requests to the cloud).
- Least cloud within 2 points of all-cloud (100.0%): **T=3** (99.4% correct, 77% to the cloud). Marked ← above.

## Threshold: gemma-4-e2b locally, gemini-3.8-flash in the cloud (165 cases scored on both)

Pure routing: score >= T goes to the cloud. With fallback: also, a local reply that is not a valid plan is retried in the cloud (the app asks the user first; counted in 'Fallback share').

| T | Cloud share | Correct (pure) | Fallback share | Correct (with fallback) |
|---|---|---|---|---|
| 0 | 100% | 100.0% | 0% | 100.0% |
| 1 ← | 92% | 99.4% | 0% | 99.4% |
| 2 | 86% | 96.4% | 1% | 97.0% |
| 3 | 77% | 91.5% | 2% | 93.9% |
| 4 | 55% | 80.6% | 8% | 88.5% |
| 5 | 42% | 72.1% | 10% | 82.4% |
| 6 | 30% | 61.8% | 18% | 80.0% |
| 7 | 22% | 58.2% | 20% | 78.2% |
| 8 | 18% | 53.9% | 22% | 76.4% |
| 9 | 12% | 48.5% | 27% | 75.8% |
| 10 | 10% | 46.7% | 29% | 75.8% |
| 11 | 8% | 45.5% | 30% | 75.8% |
| 12 | 5% | 41.8% | 34% | 75.8% |
| 13 | 4% | 41.2% | 35% | 75.8% |
| 14 | 2% | 40.0% | 36% | 75.8% |
| 15 | 2% | 40.0% | 36% | 75.8% |
| 16 | 1% | 38.8% | 37% | 75.8% |
| 17 | 1% | 38.2% | 38% | 75.8% |
| 18 | 0% | 37.6% | 38% | 75.8% |

- Best correct with fallback: **T=0** (100.0% correct, 100% of requests to the cloud).
- Least cloud within 2 points of all-cloud (100.0%): **T=1** (99.4% correct, 92% to the cloud). Marked ← above.

## Threshold: gemma-4-e4b locally, gemini-3.8-flash in the cloud (165 cases scored on both)

Pure routing: score >= T goes to the cloud. With fallback: also, a local reply that is not a valid plan is retried in the cloud (the app asks the user first; counted in 'Fallback share').

| T | Cloud share | Correct (pure) | Fallback share | Correct (with fallback) |
|---|---|---|---|---|
| 0 | 100% | 100.0% | 0% | 100.0% |
| 1 | 92% | 100.0% | 0% | 100.0% |
| 2 | 86% | 100.0% | 0% | 100.0% |
| 3 | 77% | 98.8% | 0% | 98.8% |
| 4 ← | 55% | 94.5% | 4% | 98.2% |
| 5 | 42% | 89.1% | 6% | 95.2% |
| 6 | 30% | 84.2% | 7% | 91.5% |
| 7 | 22% | 81.2% | 9% | 90.3% |
| 8 | 18% | 78.2% | 11% | 89.1% |
| 9 | 12% | 73.9% | 15% | 89.1% |
| 10 | 10% | 72.7% | 16% | 88.5% |
| 11 | 8% | 72.7% | 16% | 88.5% |
| 12 | 5% | 69.7% | 19% | 88.5% |
| 13 | 4% | 69.1% | 19% | 88.5% |
| 14 | 2% | 67.3% | 21% | 88.5% |
| 15 | 2% | 67.3% | 21% | 88.5% |
| 16 | 1% | 66.1% | 22% | 87.9% |
| 17 | 1% | 65.5% | 22% | 87.9% |
| 18 | 0% | 64.8% | 23% | 87.9% |

- Best correct with fallback: **T=2** (100.0% correct, 86% of requests to the cloud).
- Least cloud within 2 points of all-cloud (100.0%): **T=4** (98.2% correct, 55% to the cloud). Marked ← above.

## Threshold: nemotron-3.5-bolt-e4b locally, gemini-3.8-flash in the cloud (165 cases scored on both)

Pure routing: score >= T goes to the cloud. With fallback: also, a local reply that is not a valid plan is retried in the cloud (the app asks the user first; counted in 'Fallback share').

| T | Cloud share | Correct (pure) | Fallback share | Correct (with fallback) |
|---|---|---|---|---|
| 0 | 100% | 100.0% | 0% | 100.0% |
| 1 | 92% | 100.0% | 0% | 100.0% |
| 2 | 86% | 98.8% | 1% | 99.4% |
| 3 ← | 77% | 97.6% | 1% | 98.8% |
| 4 | 55% | 91.5% | 5% | 96.4% |
| 5 | 42% | 87.3% | 5% | 92.7% |
| 6 | 30% | 79.4% | 8% | 87.3% |
| 7 | 22% | 77.6% | 9% | 86.7% |
| 8 | 18% | 74.5% | 10% | 84.8% |
| 9 | 12% | 70.9% | 12% | 83.0% |
| 10 | 10% | 69.1% | 14% | 83.0% |
| 11 | 8% | 68.5% | 15% | 83.0% |
| 12 | 5% | 64.8% | 18% | 82.4% |
| 13 | 4% | 64.2% | 18% | 82.4% |
| 14 | 2% | 62.4% | 20% | 82.4% |
| 15 | 2% | 62.4% | 20% | 82.4% |
| 16 | 1% | 61.2% | 21% | 81.8% |
| 17 | 1% | 61.2% | 21% | 81.8% |
| 18 | 0% | 60.6% | 21% | 81.8% |

- Best correct with fallback: **T=1** (100.0% correct, 92% of requests to the cloud).
- Least cloud within 2 points of all-cloud (100.0%): **T=3** (98.8% correct, 77% to the cloud). Marked ← above.

## Threshold: omnicoder-9b locally, gemini-3.8-flash in the cloud (165 cases scored on both)

Pure routing: score >= T goes to the cloud. With fallback: also, a local reply that is not a valid plan is retried in the cloud (the app asks the user first; counted in 'Fallback share').

| T | Cloud share | Correct (pure) | Fallback share | Correct (with fallback) |
|---|---|---|---|---|
| 0 | 100% | 100.0% | 0% | 100.0% |
| 1 | 92% | 99.4% | 0% | 99.4% |
| 2 | 86% | 99.4% | 0% | 99.4% |
| 3 ← | 77% | 97.6% | 1% | 98.2% |
| 4 | 55% | 92.1% | 2% | 94.5% |
| 5 | 42% | 89.7% | 2% | 92.1% |
| 6 | 30% | 85.5% | 5% | 90.3% |
| 7 | 22% | 83.0% | 5% | 88.5% |
| 8 | 18% | 79.4% | 7% | 86.7% |
| 9 | 12% | 76.4% | 8% | 84.2% |
| 10 | 10% | 75.2% | 9% | 84.2% |
| 11 | 8% | 73.9% | 10% | 84.2% |
| 12 | 5% | 70.3% | 14% | 84.2% |
| 13 | 4% | 69.7% | 14% | 83.6% |
| 14 | 2% | 67.9% | 15% | 83.0% |
| 15 | 2% | 67.9% | 15% | 83.0% |
| 16 | 1% | 66.7% | 16% | 82.4% |
| 17 | 1% | 66.1% | 16% | 81.8% |
| 18 | 0% | 65.5% | 16% | 81.8% |

- Best correct with fallback: **T=0** (100.0% correct, 100% of requests to the cloud).
- Least cloud within 2 points of all-cloud (100.0%): **T=3** (98.2% correct, 77% to the cloud). Marked ← above.

## Threshold: qwen3.5-4b locally, gemini-3.8-flash in the cloud (165 cases scored on both)

Pure routing: score >= T goes to the cloud. With fallback: also, a local reply that is not a valid plan is retried in the cloud (the app asks the user first; counted in 'Fallback share').

| T | Cloud share | Correct (pure) | Fallback share | Correct (with fallback) |
|---|---|---|---|---|
| 0 | 100% | 100.0% | 0% | 100.0% |
| 1 | 92% | 100.0% | 0% | 100.0% |
| 2 | 86% | 100.0% | 0% | 100.0% |
| 3 ← | 77% | 98.2% | 1% | 98.8% |
| 4 | 55% | 91.5% | 1% | 92.7% |
| 5 | 42% | 84.8% | 3% | 87.9% |
| 6 | 30% | 78.2% | 4% | 82.4% |
| 7 | 22% | 75.2% | 5% | 80.0% |
| 8 | 18% | 71.5% | 7% | 78.2% |
| 9 | 12% | 67.9% | 8% | 75.8% |
| 10 | 10% | 66.1% | 9% | 75.2% |
| 11 | 8% | 64.8% | 10% | 74.5% |
| 12 | 5% | 61.8% | 12% | 73.3% |
| 13 | 4% | 61.2% | 12% | 73.3% |
| 14 | 2% | 59.4% | 14% | 73.3% |
| 15 | 2% | 59.4% | 14% | 73.3% |
| 16 | 1% | 58.8% | 14% | 72.7% |
| 17 | 1% | 58.2% | 14% | 72.1% |
| 18 | 0% | 57.6% | 14% | 71.5% |

- Best correct with fallback: **T=2** (100.0% correct, 86% of requests to the cloud).
- Least cloud within 2 points of all-cloud (100.0%): **T=3** (98.8% correct, 77% to the cloud). Marked ← above.

## Threshold: qwen3.5-9b locally, gemini-3.8-flash in the cloud (165 cases scored on both)

Pure routing: score >= T goes to the cloud. With fallback: also, a local reply that is not a valid plan is retried in the cloud (the app asks the user first; counted in 'Fallback share').

| T | Cloud share | Correct (pure) | Fallback share | Correct (with fallback) |
|---|---|---|---|---|
| 0 | 100% | 100.0% | 0% | 100.0% |
| 1 | 92% | 99.4% | 0% | 99.4% |
| 2 | 86% | 98.8% | 1% | 99.4% |
| 3 ← | 77% | 97.6% | 1% | 98.8% |
| 4 | 55% | 92.7% | 3% | 95.8% |
| 5 | 42% | 89.7% | 3% | 92.7% |
| 6 | 30% | 86.1% | 5% | 90.9% |
| 7 | 22% | 81.2% | 7% | 87.9% |
| 8 | 18% | 78.2% | 8% | 86.1% |
| 9 | 12% | 74.5% | 9% | 83.6% |
| 10 | 10% | 72.7% | 10% | 83.0% |
| 11 | 8% | 71.5% | 11% | 82.4% |
| 12 | 5% | 69.1% | 13% | 82.4% |
| 13 | 4% | 68.5% | 13% | 81.8% |
| 14 | 2% | 66.7% | 15% | 81.2% |
| 15 | 2% | 66.7% | 15% | 81.2% |
| 16 | 1% | 65.5% | 15% | 80.6% |
| 17 | 1% | 64.8% | 15% | 80.0% |
| 18 | 0% | 64.2% | 15% | 79.4% |

- Best correct with fallback: **T=0** (100.0% correct, 100% of requests to the cloud).
- Least cloud within 2 points of all-cloud (100.0%): **T=3** (98.8% correct, 77% to the cloud). Marked ← above.

Plots: none (matplotlib not installed).
