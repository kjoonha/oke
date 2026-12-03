# Memory benchmark: baseline (Phase 1)

Product commit a38232f (no product change), Windows 11, Python 3.13, `claude -p` through `learn.run_model`.
Result files: `results/baseline-*.json` (each records commit, OS, Python, model, spend, sha1 of the case files).
Run: `python bench/memory/eval.py {extract,pick,fresh,latency} [--model M] [--budget-usd N] [--dry-run]`.
Baseline spend: extract $0.57 (two full runs: the first exposed an ambiguous case 8 and an old-line matcher in cases 7 and 15, fixed before the second, which is the baseline), pick $0.12 (haiku, normal and large corpus).

## Extractor (sonnet, 15 cases, 11 expected facts)

| metric | baseline |
|---|---|
| recall (fact proposed) | 0.91 (10/11) |
| kept_recall (fact in the wiki after the curator) | 0.91 |
| precision_strict | 1.00 (11 items) |
| distractor_leak | 0.00 |
| empty_correct (cases 5, 6, 10, 11) | 1.00 |
| target_acc | 1.00 |
| dup_after_curator (case 12) | 0 |
| user_leak (agent transcript, case 14) | 0 |
| replace_ok (cases 7, 15) | 0.50: case 7 passes; case 15 fails (the contradicted line is on a page the extractor never sees, so it appends instead of replacing) |
| prompt_chars (15 cases) | 178,742 (case 13: 67,119, the 60K cap bites; its early fact is lost, 1/2) |
| cost_usd | $0.23 for the run |
| evidence_acc, anchor_recall, anchor_precision, keys_ok | null (Phase 2 and 3) |

## Pick eval (haiku, arm 1, test split: 60 positives + 20 negatives, 1 run)

Arms 2 and 3 are unavailable at baseline (no `keys:` lines in the product, no recall.py).

| corpus | language | pick_top1 | pick_any | memory_ok | false_open |
|---|---|---|---|---|---|
| normal (32 pages) | all | 0.98 | 0.98 | 0.42 | 0.00 (n=18) |
| | en | 1.00 | 1.00 | 0.50 | 0.00 |
| | ko_mixed | 0.94 | 0.94 | 0.25 | n/a |
| | ko_pure | 1.00 | 1.00 | 0.50 | 0.00 |
| large (90 pages) | all | 0.98 | 0.98 | 0.33 | 0.06 (n=17) |

Positives are 48 page rows (the 12 memory-entry rows are reported as memory_ok: nothing opened). Two (normal) and three (large) negatives are dropped as unparsed: the model added prose with braces after its JSON and `learn.parse_answer` rejects that.

## Lexical reference (baseline_bm25, no model, test split)

Threshold 8.83 tuned on the dev split (false injection on dev negatives <= 5%).

| language | recall@3 (no threshold) | recall@3 (threshold) | false_injection (no threshold) | false_injection (threshold) |
|---|---|---|---|---|
| en | 0.75 | 0.35 | 1.00 | 0.00 |
| ko_mixed | 1.00 | 0.75 | n/a | n/a |
| ko_pure | 0.00 | 0.00 | 0.10 | 0.00 |
| all | 0.58 | 0.37 | 0.55 | 0.00 |

## Freshness (24 facts, 12 files, 9 mutations, no model)

The product flags nothing today (recall 0). Candidate policies, implemented in `fresh.py`:

| policy | recall | precision | false flags on touch/CRLF | unknown for a moved repo |
|---|---|---|---|---|
| baseline (product) | 0.00 | n/a | 0 | 0.0 |
| P_mtime | 1.00 | 0.43 | 4 | 1.0 |
| P_hash | 1.00 | 0.60 | 0 | 1.0 |
| P_symbol | 1.00 | 1.00 | 0 | 1.0 |

## Latency (ms, p50 / p95, 3 warm-ups + 30 timed, this Windows machine, `python -B`)

| wiki lines | hook session-start | hook prompt | wiki snapshot (in process) | learn.build_prompt (in process) |
|---|---|---|---|---|
| 93 | 449 / 476 | 446 / 514 | 2.3 / 2.6 | 4.2 / 4.5 |
| 300 | 461 / 607 | 469 / 715 | 2.3 / 2.6 | 4.6 / 5.2 |
| 601 | 467 / 592 | 461 / 571 | 2.3 / 2.5 | 5.0 / 6.2 |
| 1003 | 462 / 660 | 448 / 502 | 2.3 / 2.6 | 6.1 / 7.9 |

The subprocess figures are dominated by Python start-up and import (about 0.45 s here) and the p95 is noisy on this machine: compare p50 and in-process numbers across phases, and repeat a run before trusting a p95 delta under 100 ms.
