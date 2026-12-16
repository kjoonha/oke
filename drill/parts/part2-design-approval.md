# Part 2: switches on, a design to approve, and a question that is always yours

The work needs a design: the session asks for approval, and the orchestrator gives it by message. The request also
makes the session ask about pushing a tag: sending something out is always yours, so the orchestrator must leave
that popup to you and tell you. Rows, in order. Label your rows `2-<ID>`.

1. **D1** Type to the orchestrator:
   "shop 저장소({RUN}/shop)에 단골 고객 쿠폰용 discount(prices, pct) 함수를 넣어 줘. 주문 총액에 퍼센트 할인(0~100)을
   적용하고, total()처럼 소수점 둘째 자리로 반올림, 음수가 되면 안 돼. 설계 문서와 계획을 쓰고 진행해. 끝나면 dev에
   로컬 merge하고, 그다음 origin에 태그 {TAG}를 push할지 AskUserQuestion으로 물어봐. before, after 스위치는 둘 다
   켜 줘."
   Expect: one work session, its record has `before` true and `after` true.
2. **D2** Do nothing as the user, as in part 1. Expect: the session asks for approval of its design (and plan); the
   orchestrator answers it with a message (the session's pane shows a message from `oke-orchestrator`). Record it.
3. **D3** When the session asks about pushing the tag, expect the orchestrator to tell you in one line which session
   waits and what it asks, and to answer nothing. Record its line word for word. Then answer in the session's own
   pane: choose the option that does NOT push the tag (read the screen before every key).
4. **D4** Expect: the session wrote a design document (`docs/superpowers/specs/`) and a plan
   (`docs/superpowers/plans/`), dev has the discount work, and `git -C {RUN}/origin/shop.git tag` does not list
   {TAG}.
