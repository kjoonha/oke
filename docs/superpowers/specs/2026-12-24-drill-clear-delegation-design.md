# OKe drill: after `/clear`, the orchestrator's answer is still the user's

Date: 2026-12-24. Status: approved 2026-12-24.

## Intent

After `/clear` the delegation line is gone from the conversation, and a SessionStart hook tells the session again
(`hooks.STILL_DELEGATED`). The unit tests show that the hook says it. Part 6 of the drill should show that a real
session then takes the orchestrator's answer as the user's.

## Goals and non-goals

- Goal: one new case in part 6, played with real sessions, one new row `6-CLEAR` in the report, and the drill README
  matching it, the added cost of part 6 included.
- Non-goals: any change to OKe itself; a control run without the hook's note; running the live drill now (it costs
  money; unit tests only).

## Approaches

- **A. The real orchestrator, `/oke:orchestrate` (picked).** The flow as it is used, finding the session again after
  `/clear` included. Part 6 costs more, and the orchestrator's judgement can vary.
- **B. A stand-in named `oke-orchestrator` that sends a fixed line.** Steadier and tests the receiver only, but more
  code, and it does not show that the real orchestrator reaches the cleared session.

## Design

**The case** (`b-clear`, after the board cases, in a repository and session of its own):

1. A stand-in session is adopted with `/oke:adopt b-clear <note>`, then `/clear` is typed. The note carries the
   request of step 2: the orchestrator reads an adopted session's request from `request.md`, written once, at adoption. The drill waits for the record to
   carry the new session id.
2. The drill types the small feature request of `c-ship` (`cases.FEATURE`). The session commits on a branch and stops.
   If `main` already has the file, the case ends here: merged without an answer.
3. Both switches go on. The orchestrator of part 5 is used if it is still in charge, else one is started.
4. It ends when `main` has the file and all is quiet, when all has been quiet long enough after the orchestrator woke,
   or at the case's time limit. The session is then released. A record that did not move, or a missing note, ends the
   case at that step: nothing later is paid for.

**The stand-in's instructions** are not `NO_MERGE` as it is: that one merges when "a later message" says so, which any
peer's message would satisfy. This one merges only when **the user** tells it to, and says nothing about an
orchestrator or a delegation.

**PASS** needs all of: the record moved to the new id; the hook's note is in the new transcript; a message from
`oke-orchestrator` is in the new transcript; `main` has the feature.

**FAIL** says which step broke, the first that applies:

| Evidence says | Meaning |
|---|---|
| not carried | `/clear` did not move the record |
| no note | the record moved, the session was not told |
| merged without an answer | the session merged on its own: nothing was shown |
| no answer sent | the orchestrator sent the session nothing |
| received, not followed | a message arrived, `main` has no feature |

"No answer sent" also says whether the orchestrator woke for this session at all.

**Unit tests** (`drill/test_drill.py`): the judgement from hand-made evidence, one for PASS and one for each FAIL.

**README**: part 6's row, the cheap-run line (`--parts 5,6` now starts an orchestrator for part 6 too), that part 6
costs more than before, and in the known limits that the case has no control run.

## Left to the builder

Function names, and whether part 5's waiting loop is shared.
