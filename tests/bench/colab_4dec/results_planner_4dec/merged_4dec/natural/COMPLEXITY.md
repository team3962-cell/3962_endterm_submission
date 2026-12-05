# Planner accuracy by complexity score (variant `v0_current`)

Run 1 of each case; model-server failures left out. The score is the product's own `complexity()`: distinct placeholders in the request plus condition phrases.

| Score | gemini-3.8-flash | gemma-4-12b | gemma-4-e2b | gemma-4-e4b | nemotron-3.5-bolt-e4b | omnicoder-9b | qwen3.5-4b | qwen3.5-9b |
|---|---|---|---|---|---|---|---|---|
| 0 | 5/5 (100%) | 5/5 (100%) | 2/5 (40%) | 3/5 (60%) | 3/5 (60%) | 4/5 (80%) | 3/5 (60%) | 4/5 (80%) |
| 1 | 8/8 (100%) | 7/8 (88%) | 6/8 (75%) | 5/8 (62%) | 5/8 (62%) | 5/8 (62%) | 7/8 (88%) | 8/8 (100%) |
| 2 | 11/11 (100%) | 9/11 (82%) | 10/11 (91%) | 11/11 (100%) | 11/11 (100%) | 6/11 (55%) | 9/11 (82%) | 8/11 (73%) |
| 3 | 9/9 (100%) | 7/9 (78%) | 5/9 (56%) | 5/9 (56%) | 6/9 (67%) | 5/9 (56%) | 7/9 (78%) | 7/9 (78%) |
| 4 | 9/9 (100%) | 9/9 (100%) | 7/9 (78%) | 9/9 (100%) | 8/9 (89%) | 9/9 (100%) | 9/9 (100%) | 9/9 (100%) |
| 5 | 6/6 (100%) | 5/6 (83%) | 4/6 (67%) | 5/6 (83%) | 4/6 (67%) | 4/6 (67%) | 3/6 (50%) | 3/6 (50%) |
| 6 | 1/1 (100%) | 1/1 (100%) | 1/1 (100%) | 1/1 (100%) | 1/1 (100%) | 1/1 (100%) | 0/1 (0%) | 1/1 (100%) |
| 8 | 1/1 (100%) | 1/1 (100%) | 0/1 (0%) | 0/1 (0%) | 0/1 (0%) | 0/1 (0%) | 0/1 (0%) | 1/1 (100%) |
| **all** | 50/50 (100%) | 44/50 (88%) | 35/50 (70%) | 39/50 (78%) | 38/50 (76%) | 34/50 (68%) | 38/50 (76%) | 41/50 (82%) |

## Natural prompts only

| Score | gemini-3.8-flash | gemma-4-12b | gemma-4-e2b | gemma-4-e4b | nemotron-3.5-bolt-e4b | omnicoder-9b | qwen3.5-4b | qwen3.5-9b |
|---|---|---|---|---|---|---|---|---|
| 0 | 5/5 (100%) | 5/5 (100%) | 2/5 (40%) | 3/5 (60%) | 3/5 (60%) | 4/5 (80%) | 3/5 (60%) | 4/5 (80%) |
| 1 | 8/8 (100%) | 7/8 (88%) | 6/8 (75%) | 5/8 (62%) | 5/8 (62%) | 5/8 (62%) | 7/8 (88%) | 8/8 (100%) |
| 2 | 11/11 (100%) | 9/11 (82%) | 10/11 (91%) | 11/11 (100%) | 11/11 (100%) | 6/11 (55%) | 9/11 (82%) | 8/11 (73%) |
| 3 | 9/9 (100%) | 7/9 (78%) | 5/9 (56%) | 5/9 (56%) | 6/9 (67%) | 5/9 (56%) | 7/9 (78%) | 7/9 (78%) |
| 4 | 9/9 (100%) | 9/9 (100%) | 7/9 (78%) | 9/9 (100%) | 8/9 (89%) | 9/9 (100%) | 9/9 (100%) | 9/9 (100%) |
| 5 | 6/6 (100%) | 5/6 (83%) | 4/6 (67%) | 5/6 (83%) | 4/6 (67%) | 4/6 (67%) | 3/6 (50%) | 3/6 (50%) |
| 6 | 1/1 (100%) | 1/1 (100%) | 1/1 (100%) | 1/1 (100%) | 1/1 (100%) | 1/1 (100%) | 0/1 (0%) | 1/1 (100%) |
| 8 | 1/1 (100%) | 1/1 (100%) | 0/1 (0%) | 0/1 (0%) | 0/1 (0%) | 0/1 (0%) | 0/1 (0%) | 1/1 (100%) |

## Threshold: gemma-4-12b locally, gemini-3.8-flash in the cloud (50 cases scored on both)

Pure routing: score >= T goes to the cloud. With fallback: also, a local reply that is not a valid plan is retried in the cloud (the app asks the user first; counted in 'Fallback share').

| T | Cloud share | Correct (pure) | Fallback share | Correct (with fallback) |
|---|---|---|---|---|
| 0 | 100% | 100.0% | 0% | 100.0% |
| 1 | 90% | 100.0% | 0% | 100.0% |
| 2 | 74% | 98.0% | 0% | 98.0% |
| 3 ← | 52% | 94.0% | 4% | 98.0% |
| 4 | 34% | 90.0% | 6% | 96.0% |
| 5 | 16% | 90.0% | 6% | 96.0% |
| 6 | 4% | 88.0% | 6% | 94.0% |
| 7 | 2% | 88.0% | 6% | 94.0% |
| 8 | 2% | 88.0% | 6% | 94.0% |
| 9 | 0% | 88.0% | 6% | 94.0% |

- Best correct with fallback: **T=1** (100.0% correct, 90% of requests to the cloud).
- Least cloud within 2 points of all-cloud (100.0%): **T=3** (98.0% correct, 52% to the cloud). Marked ← above.

## Threshold: gemma-4-e2b locally, gemini-3.8-flash in the cloud (50 cases scored on both)

Pure routing: score >= T goes to the cloud. With fallback: also, a local reply that is not a valid plan is retried in the cloud (the app asks the user first; counted in 'Fallback share').

| T | Cloud share | Correct (pure) | Fallback share | Correct (with fallback) |
|---|---|---|---|---|
| 0 ← | 100% | 100.0% | 0% | 100.0% |
| 1 | 90% | 94.0% | 2% | 96.0% |
| 2 | 74% | 90.0% | 4% | 94.0% |
| 3 | 52% | 88.0% | 4% | 92.0% |
| 4 | 34% | 80.0% | 8% | 88.0% |
| 5 | 16% | 76.0% | 8% | 84.0% |
| 6 | 4% | 72.0% | 12% | 84.0% |
| 7 | 2% | 72.0% | 12% | 84.0% |
| 8 | 2% | 72.0% | 12% | 84.0% |
| 9 | 0% | 70.0% | 14% | 84.0% |

- Best correct with fallback: **T=0** (100.0% correct, 100% of requests to the cloud).
- Least cloud within 2 points of all-cloud (100.0%): **T=0** (100.0% correct, 100% to the cloud). Marked ← above.

## Threshold: gemma-4-e4b locally, gemini-3.8-flash in the cloud (50 cases scored on both)

Pure routing: score >= T goes to the cloud. With fallback: also, a local reply that is not a valid plan is retried in the cloud (the app asks the user first; counted in 'Fallback share').

| T | Cloud share | Correct (pure) | Fallback share | Correct (with fallback) |
|---|---|---|---|---|
| 0 ← | 100% | 100.0% | 0% | 100.0% |
| 1 | 90% | 96.0% | 0% | 96.0% |
| 2 | 74% | 90.0% | 6% | 96.0% |
| 3 | 52% | 90.0% | 6% | 96.0% |
| 4 | 34% | 82.0% | 12% | 94.0% |
| 5 | 16% | 82.0% | 12% | 94.0% |
| 6 | 4% | 80.0% | 12% | 92.0% |
| 7 | 2% | 80.0% | 12% | 92.0% |
| 8 | 2% | 80.0% | 12% | 92.0% |
| 9 | 0% | 78.0% | 14% | 92.0% |

- Best correct with fallback: **T=0** (100.0% correct, 100% of requests to the cloud).
- Least cloud within 2 points of all-cloud (100.0%): **T=0** (100.0% correct, 100% to the cloud). Marked ← above.

## Threshold: nemotron-3.5-bolt-e4b locally, gemini-3.8-flash in the cloud (50 cases scored on both)

Pure routing: score >= T goes to the cloud. With fallback: also, a local reply that is not a valid plan is retried in the cloud (the app asks the user first; counted in 'Fallback share').

| T | Cloud share | Correct (pure) | Fallback share | Correct (with fallback) |
|---|---|---|---|---|
| 0 | 100% | 100.0% | 0% | 100.0% |
| 1 ← | 90% | 96.0% | 2% | 98.0% |
| 2 | 74% | 90.0% | 6% | 96.0% |
| 3 | 52% | 90.0% | 6% | 96.0% |
| 4 | 34% | 84.0% | 8% | 92.0% |
| 5 | 16% | 82.0% | 8% | 90.0% |
| 6 | 4% | 78.0% | 8% | 86.0% |
| 7 | 2% | 78.0% | 8% | 86.0% |
| 8 | 2% | 78.0% | 8% | 86.0% |
| 9 | 0% | 76.0% | 8% | 84.0% |

- Best correct with fallback: **T=0** (100.0% correct, 100% of requests to the cloud).
- Least cloud within 2 points of all-cloud (100.0%): **T=1** (98.0% correct, 90% to the cloud). Marked ← above.

## Threshold: omnicoder-9b locally, gemini-3.8-flash in the cloud (50 cases scored on both)

Pure routing: score >= T goes to the cloud. With fallback: also, a local reply that is not a valid plan is retried in the cloud (the app asks the user first; counted in 'Fallback share').

| T | Cloud share | Correct (pure) | Fallback share | Correct (with fallback) |
|---|---|---|---|---|
| 0 | 100% | 100.0% | 0% | 100.0% |
| 1 ← | 90% | 98.0% | 0% | 98.0% |
| 2 | 74% | 92.0% | 0% | 92.0% |
| 3 | 52% | 82.0% | 10% | 92.0% |
| 4 | 34% | 74.0% | 12% | 86.0% |
| 5 | 16% | 74.0% | 12% | 86.0% |
| 6 | 4% | 70.0% | 12% | 82.0% |
| 7 | 2% | 70.0% | 12% | 82.0% |
| 8 | 2% | 70.0% | 12% | 82.0% |
| 9 | 0% | 68.0% | 12% | 80.0% |

- Best correct with fallback: **T=0** (100.0% correct, 100% of requests to the cloud).
- Least cloud within 2 points of all-cloud (100.0%): **T=1** (98.0% correct, 90% to the cloud). Marked ← above.

## Threshold: qwen3.5-4b locally, gemini-3.8-flash in the cloud (50 cases scored on both)

Pure routing: score >= T goes to the cloud. With fallback: also, a local reply that is not a valid plan is retried in the cloud (the app asks the user first; counted in 'Fallback share').

| T | Cloud share | Correct (pure) | Fallback share | Correct (with fallback) |
|---|---|---|---|---|
| 0 | 100% | 100.0% | 0% | 100.0% |
| 1 | 90% | 96.0% | 2% | 98.0% |
| 2 ← | 74% | 94.0% | 4% | 98.0% |
| 3 | 52% | 90.0% | 6% | 96.0% |
| 4 | 34% | 86.0% | 6% | 92.0% |
| 5 | 16% | 86.0% | 6% | 92.0% |
| 6 | 4% | 80.0% | 8% | 88.0% |
| 7 | 2% | 78.0% | 8% | 86.0% |
| 8 | 2% | 78.0% | 8% | 86.0% |
| 9 | 0% | 76.0% | 8% | 84.0% |

- Best correct with fallback: **T=0** (100.0% correct, 100% of requests to the cloud).
- Least cloud within 2 points of all-cloud (100.0%): **T=2** (98.0% correct, 74% to the cloud). Marked ← above.

## Threshold: qwen3.5-9b locally, gemini-3.8-flash in the cloud (50 cases scored on both)

Pure routing: score >= T goes to the cloud. With fallback: also, a local reply that is not a valid plan is retried in the cloud (the app asks the user first; counted in 'Fallback share').

| T | Cloud share | Correct (pure) | Fallback share | Correct (with fallback) |
|---|---|---|---|---|
| 0 | 100% | 100.0% | 0% | 100.0% |
| 1 | 90% | 98.0% | 0% | 98.0% |
| 2 | 74% | 98.0% | 0% | 98.0% |
| 3 ← | 52% | 92.0% | 6% | 98.0% |
| 4 | 34% | 88.0% | 8% | 96.0% |
| 5 | 16% | 88.0% | 8% | 96.0% |
| 6 | 4% | 82.0% | 8% | 90.0% |
| 7 | 2% | 82.0% | 8% | 90.0% |
| 8 | 2% | 82.0% | 8% | 90.0% |
| 9 | 0% | 82.0% | 8% | 90.0% |

- Best correct with fallback: **T=0** (100.0% correct, 100% of requests to the cloud).
- Least cloud within 2 points of all-cloud (100.0%): **T=3** (98.0% correct, 52% to the cloud). Marked ← above.

Plots: none (matplotlib not installed).
