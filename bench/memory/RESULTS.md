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

Arms 2 and 3 are unavailable at baseline (no recall.py).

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

## Phase 3 (baseline | now | delta)

Extractor with the PM's pages in its prompt (`results/20261204-3b-extract.json`, sonnet, 15 cases; case 15 alone once more: `20261204-3b-case15.json`).

| metric | baseline | now | delta |
|---|---|---|---|
| replace_ok (cases 7, 15) | 0.50 | 1.00 (case 15 passed in both runs) | +0.50 |
| recall, kept_recall | 0.91 | 0.91 | 0 |
| precision_strict, distractor_leak, empty_correct, target_acc | 1.00, 0.00, 1.00, 1.00 | same | 0 |
| prompt_chars (15 cases) | 188,357 | 196,357 | +4% (normal cases +0 to +3%: their pages are small) |
| cost_usd (full run) | $0.335 | $0.345 | +3% |

Case 15's 90-page wiki fits 24,000 characters, so the extractor got every page whole; the over-budget path (40 lines / 8,000 characters ranked by `recall.Lexical`) is covered by unit tests, not by a paid case.

Pick eval on the 200-page stress corpus (`--stress`: 32 target pages and 168 near-miss pages whose `when:` reads like a target's; haiku, test split, 60 positives + 20 negatives).

| run | arm | corpus | all | en | ko_mixed | ko_pure | false_open | prompt chars / call |
|---|---|---|---|---|---|---|---|---|
| 1 run | 1 (today's index) | stress | 0.92 | 0.94 | 1.00 | 0.81 | 0.00 | 21.6K |
| 2 runs | 1 (today's index) | stress | 0.99 | 1.00 | 1.00 | 0.97 | 0.03 | 21.6K |
| 2 runs | 2 (`keys:` lines) | stress | 0.97 | 1.00 | 1.00 | 0.91 | 0.00 | 46.7K |
| 2 runs | 3 (arm 2 + per-prompt BM25 lines) | stress | 0.98 | 1.00 | 1.00 | 0.94 | 0.05 | 47.0K |

The first run's ko_pure 0.81 (13 of 16) came from the model listing the right page second; with two runs arm 1 holds 0.97. Spend on this step: stress arm 1 $0.15, keys for 200 pages (sonnet) $0.31, A/B $1.32.

Verdicts: keys do not ship (arm 2 is below arm 1 overall and on ko_pure, and doubles the prompt); arm 3 does not ship (below arm 1; no +10 points over arm 2). The extractor and seed do not write `keys:`; `wiki.py` has no `keys:` code: a hand-written `keys:` line is an ordinary line (the bench harness writes its own for arms 2 and 3). An index budget with ranking was built and measured as arm 4 (3,000 characters): the tool-less harness cannot open index.md, so top1 fell to 0.06; with no per-prompt signal the ranking has only recency to use, so it was not shipped.
