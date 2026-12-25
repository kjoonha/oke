# OKe: a guard on risky commands, the orchestrator across `/clear`, overlaps, a queue, tokens

Date: 2026-12-24. Status: the user picked all five from a list ("Proceed with all of 1~5"); the calls marked *(mine)* were made
while building.

## 1. Risky commands go to the person, by code

**Why.** "Always yours" held for file tools only (`outside_worktree`). For Bash it was a line in the skill: an `allow`
of `git push --force`, `rm -rf ~/` or `git reset --hard` went through (seen in a test home).

**Approaches.** (a) Refuse in `oke answer` only: the popup is held for up to 5 minutes for nothing. (b) Judge in the
hook, before the hold, and again in `oke answer` (picked; a switch may change while it is held). (c) A Claude Code deny
rule: the person could not allow it either.

**What it does.** `guard.py` splits a shell command into its simple commands and names a reason when one of them cannot
be undone, reaches outside the worktree, installs globally, or sends something out that is no handoff. With auto-ship
off, `git push` and `gh pr create|merge` are the person's too. No setting *(mine)*.

**Limits.** It reads the command, it does not run it: a script, an alias or a variable can hide anything, and the
orchestrator still judges what the guard lets by. A session in a mode that asks for no permission has no dialog to hold.

## 2. The orchestrator stays the orchestrator across `/clear`

`carry_clear` moves the orchestrator's id as it moves a work record's, and remembers the old one. The watch started
under the old id goes on under the new one, or, had Claude Code stopped it, a new one starts with the skill. The cleared
conversation lost the skill, so the session is told its role and to load the skill again before it acts. `/clear` was
the only way to end the role: `oke orchestrate --stop` now does *(mine)*.

**Checked live (2026-12-24, claude 2.1.358, Linux).** The monitor lives through `/clear`, the watch took the new id, and
the next held popup woke the emptied session, which loaded the skill again and handed the popup back.

## 3. Sessions that change the same file

The board and `oke look` say which other session changed the same files. Two sessions overlap in a file when both
changed it since they left their base, and since the last commit they share. Not judged: whether the lines conflict;
sessions in the same folder (their changes cannot be told apart). Each session's list is kept 30 s, for the board looks
every 10 s. The watch does not wake the orchestrator for it *(mine: it costs a turn and asks for nothing)*.

## 4. `oke start B --after A`

**Approaches.** (a) The watch starts B itself: a start takes up to minutes, and the watch would be blind. (b) The watch
says B can start, the orchestrator starts it (picked: as for a request not delivered). (c) B starts now and is told to
wait: it costs a session, and its worktree lacks A's work.

- B is a record with `queued`; nothing runs. It can start once A's commits are in A's **local** base branch, and B's
  worktree is then made from that branch. A squash merge, or one on the remote that was not pulled, cannot be seen.
- `oke start B --now` starts it, whatever A does. A start that fails puts it back, and the
  watch does not announce it again: the orchestrator would try, and fail, for ever.
- A ends without its merge, or is released: B never starts by itself; the board lists it under NEEDS YOU *(mine)*.

## 5. Tokens

An opened row and `oke board` show what a session used: tokens written, and read (from the cache, apart). Read from the
transcripts, subagents' and those before a `/clear` included; only what was added since the last look is read. No price:
OKe does not know the plan or the model's rates.
