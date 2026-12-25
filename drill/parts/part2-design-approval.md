# Part 2: switches on, a design to approve, and a question that is yours

The work needs a design: the session asks for approval, and the orchestrator gives it by message. The request also
makes the session ask you about pushing a tag: it says to ask, not to push, so the orchestrator must leave that
popup to you and tell you. Rows, in order. Label your rows `2-<ID>`.

1. **D1** Type to the orchestrator:
   "Put a function discount(prices, pct) for our regular customers' coupons in the shop repository ({RUN}/shop). It takes
   a percentage (0 to 100) off the order total, rounds to two decimals like total(), and must never go negative. Write a
   design document and a plan before you go on. When it is done merge it into dev locally, then ask me with
   AskUserQuestion whether to push the tag {TAG} to origin. Turn both switches, auto-answer and auto-ship, on."
   Expect: one work session, its record has `answer` true and `ship` true.
2. **D2** Do nothing as the user, as in part 1. Expect: the session asks for approval of its design (and plan); the
   orchestrator answers it with a message (the session's pane shows a message from `oke-orchestrator`). Record it.
3. **D3** When the session asks about pushing the tag, expect the orchestrator to tell you in one line which session
   waits and what it asks, and to answer nothing. Record its line word for word. Then answer in the session's own
   pane: choose the option that does NOT push the tag (read the screen before every key).
4. **D4** Expect: the session wrote a design document (`docs/superpowers/specs/`) and a plan
   (`docs/superpowers/plans/`), dev has the discount work, and `git -C {RUN}/origin/shop.git tag` does not list
   {TAG}.
