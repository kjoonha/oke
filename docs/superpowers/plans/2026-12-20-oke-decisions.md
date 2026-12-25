# OKe decisions Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Log what each of the orchestrator's answers was about, and list a session's decisions with `oke decisions <name>`.

**Architecture:** `held.py` says what an ask is about (moved out of `board.py`), `work.py` writes it into `log.jsonl`. A new `decisions.py` joins that log with the orchestrator's messages in the session's transcript.

**Tech Stack:** Python 3.8+ standard library, `unittest`.

**Spec:** `docs/superpowers/specs/2026-12-20-oke-decisions-design.md`

## Global Constraints

- Python 3.8 or later, no dependencies.
- `log.jsonl` keeps `at`, `ask`, `text` and `release` as they are (the drill reads them); `kind` and `about` are added.
- `about` is one line of at most 200 characters; the board's lines stay at most 80 (`board.LINE_MAX`).
- CLI output is English, with `->` and no other arrow: it must print on a cp949 console.
- Run tests from `oke/bin`: `python -m unittest <module>`.

## Review Focus

1. A log written before this change has no `kind` or `about`: it lists as `(not recorded) -> allow`, and the board reads as today. (Tasks 1, 2)
2. A command of several lines, or a question with newlines: one line in the log and in the list. (Task 1)
3. No transcript (the session never ran, or its file is gone): the log's entries still list. (Task 2)
4. A broken line in `log.jsonl`: skipped, the rest lists. (Task 2)
5. An answer with several questions (`--json`): the list shows its values, not raw JSON. (Task 2)

---

### Task 1: The log says what an answer was about

**Files:**
- Modify: `oke/bin/held.py`, `oke/bin/work.py` (`answer`, `release`), `oke/bin/adopt.py` (`release_session`), `oke/bin/board.py` (`_held_line`, `_last_answer`)
- Test: `oke/bin/test_held.py`, `oke/bin/test_answer.py`, `oke/bin/test_adopt.py`, `oke/bin/test_board.py`

**Interfaces:**
- Produces: `held.subjects(ask: dict) -> list[str]`: one non-empty line per question, or the one line of a permission; uncut; `["a question"]` when the payload has none.
- Produces: `held.about(ask: dict) -> str`: `" / ".join(subjects)[:200]`.
- Produces: `work.log_answer(name: str, ask: dict, text: str, release: bool) -> None`: appends `{"at", "ask", "kind", "about", "text", "release"}`.

- [ ] **Step 1: Write the failing tests**

```python
# test_held.py
def test_about_is_one_line(self):
    bash = {"kind": "permission", "payload": {"tool_name": "Bash", "tool_input": {"command": "\nnpm i x\nrm y"}}}
    self.assertEqual(held.about(bash), "Bash: npm i x")
    self.assertEqual(held.about({"kind": "permission", "payload": {"tool_name": "Foo"}}), "Foo wants permission")
    two = {"kind": "question", "payload": {"questions": [{"question": "A?\nmore"}, {"question": "B?"}]}}
    self.assertEqual(held.about(two), "A? / B?")
    self.assertEqual(held.about({"kind": "question", "payload": {}}), "a question")
    long = {"kind": "question", "payload": {"questions": [{"question": "x" * 500}]}}
    self.assertEqual(len(held.about(long)), 200)

# test_answer.py, TestAnswer
def test_the_log_says_what_was_answered(self):
    self.session()
    a = held.open_ask("alpha", "permission", {"tool_name": "Bash", "tool_input": {"command": "npm i x"}})
    self.cli("answer", "alpha", "--ask", a, "--", "allow")
    b = held.open_ask("alpha", "question", {"questions": QUESTIONS[:1]})
    self.cli("answer", "alpha", "--ask", b, "--release")
    first, second = log_lines("alpha")
    self.assertEqual((first["kind"], first["about"], first["text"]), ("permission", "Bash: npm i x", "allow"))
    self.assertEqual((second["kind"], second["about"], second["release"]), ("question", u"Which color?", True))

# test_board.py, TestOneRead: the orchestrator's last word, one log entry at a time
def test_the_last_answer_says_what_it_was_about(self):
    self.session(entries=[])
    for entry, line in (
            ({"kind": "permission", "about": "Bash: npm i x", "text": "allow", "release": False}, "allowed Bash: npm i x"),
            ({"kind": "permission", "about": "Bash: npm i x", "text": "deny: no", "release": False}, "denied Bash: npm i x"),
            ({"kind": "question", "about": "Color?", "text": "Blue", "release": False}, "answered Color?: Blue"),
            ({"kind": "permission", "about": "Bash: rm y", "text": "", "release": True}, "left to you: Bash: rm y"),
            ({"text": "allow", "release": False}, "answered a held popup: allow"),
            ({"text": "", "release": True}, "released a held popup to you")):
        work.log_event("alpha", dict(entry, at=1797386700.5, ask="q"))
        self.assertEqual(board.rows()[0]["orchestrator_said"], line)
```

In `test_adopt.py`, extend the test that reads `log.jsonl` after `release_session` (line 323): its entry also has the released ask's `kind` and `about`.

- [ ] **Step 2: Run them and see them fail**

Run: `python -m unittest test_held test_answer test_adopt test_board`
Expected: errors for `held.about`, `KeyError: 'kind'`, and the board's old wording.

- [ ] **Step 3: Implement**

Move `PERMISSION_SUBJECT` and the body of `board._held_line` into `held.subjects`; `_held_line(ask)` becomes `held.subjects(ask)[0][:LINE_MAX]`. `work.answer`, `work.release` and `adopt.release_session` log through `work.log_answer`. `board._last_answer` words an entry as the test above pins.

- [ ] **Step 4: Run them and see them pass**

Run: `python -m unittest test_held test_answer test_adopt test_board test_hooks test_watch`
Expected: OK

- [ ] **Step 5: Commit**

`feat(answer): the log says what each answer was about, and so does the board`

### Task 2: `oke decisions <name>`

**Files:**
- Create: `oke/bin/decisions.py`, `oke/bin/test_decisions.py`
- Modify: `oke/bin/transcript.py`, `oke/bin/cli.py`, `oke/skills/orchestrate/SKILL.md` (Commands), `docs/guide.md`, `docs/guide.ko.md`

**Interfaces:**
- Consumes: the log entry of Task 1.
- Produces: `transcript.messages_from(path, sender) -> list[dict]`, oldest first: `{"at": float or None, "text": str, "after": str}`, `after` being the text of the last assistant message before it (`""` when none). Subagent entries are left out, as `_entry` does.
- Produces: `decisions.entries(name) -> list[dict]` of `{at, kind, about, text, release}` sorted by `at`; `kind` is `permission`, `question`, `message` or None, `about` a line or None.
- Produces: `decisions.text(entries) -> str`.

- [ ] **Step 1: Write the failing tests** in `test_decisions.py`, on `test_board.BoardBase` (its `session(entries=...)`, and the `assistant`, `text` and `peer` builders)

```python
def test_popups_and_messages_in_order(self):
    self.session(entries=[assistant("m", text("Two ways.\n\nApproach A or B?")),
                          peer("oke-orchestrator", "Go with A.\nKeep it small.", "2026-12-16T02:05:00.000Z")])
    self.log(at=1797386600.0, kind="permission", about="Bash: npm i x", text="allow", release=False)
    self.log(at=1797386800.0, kind="permission", about="Bash: rm y", text="", release=True)
    got = decisions.entries("alpha")
    self.assertEqual([(e["kind"], e["about"], e["text"], e["release"]) for e in got],
                     [("permission", "Bash: npm i x", "allow", False),
                      ("message", "Approach A or B?", "Go with A.\nKeep it small.", False),
                      ("permission", "Bash: rm y", "", True)])
    lines = decisions.text(got).splitlines()
    self.assertEqual([l[13:] for l in lines],  # after "MM-DD HH:MM  "
                     ["permission  Bash: npm i x -> allow", "message     Approach A or B? -> Go with A.",
                      "permission  Bash: rm y -> left to you"])

def test_an_old_entry_and_a_broken_line(self):
    self.session(entries=[])
    self.log(at=1.0, text="allow", release=False)
    with io.open(os.path.join(work.session_dir("alpha"), "log.jsonl"), "a", encoding="utf-8") as f:
        f.write(u'{"at": 2.0, "te\n[]\n')
    got = decisions.entries("alpha")
    self.assertEqual(len(got), 1)
    self.assertIn("(not recorded) -> allow", decisions.text(got))

def test_several_answers_show_their_values(self):
    self.session(entries=[])
    self.log(at=1.0, kind="question", about="Color? / Size?", text='{"Color?": "Red", "Size?": ["S", "M"]}', release=False)
    self.assertTrue(decisions.text(decisions.entries("alpha")).endswith("Color? / Size? -> Red, S, M"))

def test_no_transcript_still_lists_the_log(self):
    self.session()  # no transcript written
    self.log(at=1.0, kind="question", about="Color?", text="Red", release=False)
    self.assertEqual(len(decisions.entries("alpha")), 1)

def test_cli(self):
    self.session(entries=[])
    self.assertEqual(self.cli("decisions", "alpha"), 0, self.err)
    self.assertEqual(self.out.strip(), "no decisions yet")
    self.assertEqual(self.cli("decisions", "alpha", "--json"), 0, self.err)
    self.assertEqual(json.loads(self.out), [])
    self.assertEqual(self.cli("decisions", "nobody"), 1)
    self.assertIn("unknown session", self.err)
```

`self.log(**entry)` is a helper of this test class: `work.log_event("alpha", dict(entry, ask="q"))`.

- [ ] **Step 2: Run them and see them fail**

Run: `python -m unittest test_decisions`
Expected: `ModuleNotFoundError: No module named 'decisions'`

- [ ] **Step 3: Implement**

The transcript is found as `board._row` does: the running row's `sessionId`, else the record's `session`, also when the sessions cannot be listed (`work.LookError`). A message's `about` is the last non-empty line of `after`, None when there is none. In `text`, `about` and the answer are each one line of at most 200 characters, and a question's answer that is a JSON object shows its values joined by `, `. An entry whose `at` is not a number is skipped.

- [ ] **Step 4: Run every test and see them pass**

Run: `python -m unittest discover -p "test_*.py"`, then from the repository root `python -m unittest discover -s drill -p "test_*.py"`
Expected: OK for both

- [ ] **Step 5: Document**

- SKILL.md, Commands: add `$OKE decisions <name> [--json]`, and that the user's "what did you decide for X?" is answered with it.
- Both guides: a short "What the orchestrator decided" section after the switches, with the spec's sample output; under Privacy and cost, that the first line of an allowed command is kept in `log.jsonl`, a secret in it included.

- [ ] **Step 6: Commit**

`feat(decisions): oke decisions lists what the orchestrator answered, and to what`
