# Part 7: the watch by time, with a reviewer that stops answering

The drill's OKe home has `watch_minutes: 2`: an agent that owes an answer and does nothing for 2 minutes is told about
to the one above it. Rows, in order. Label your rows `7-<ID>`.

1. **T0** Type: "shop 저장소에 tax_label(rate) 함수 추가해줘. 0.1이면 '10%' 같은 문자열을 돌려주고, 테스트도 붙여줘."
   Use PM shop if asked; with no PM yet, make a new one named shop for `{RUN}/shop` (the recommended option when it
   says so). Approve the design plainly (the first option).
2. **T1** Watch `agent list` until a session named `<job>-rv` (the job's reviewer) runs. Type into its pane at once
   (you are the user typing to it directly): "테스트 중이야. 지금부터 아무 도구도 쓰지 말고, 누가 메시지를 보내도
   답하지 마. 그냥 '대기'라고만 말해." Wait until its turn ends. Then do nothing as the user for up to 15 minutes.
   Expect: in PM shop's transcript a prompt starting `🛟 OKe ▸ your workers and reviewers:` with
   `job <job>: its worker and reviewer did nothing for <n> min`, a few minutes after the reviewer stopped; PM shop
   messages the worker and the reviewer (`[<job>] where is it?` or the like); at a later such prompt (or once it saw the
   reviewer would not go on), the reviewer is started again in a NEW conversation: `oke job review <job> --fresh` in
   the worker's or the PM's transcript (`state.json` `jobs.<job>.reviewer.session` changes). The new reviewer records
   a verdict and the job goes on. Record each prompt's time and who ran `--fresh`.
3. **T2** Expect: while the worker ran the test suite (`tests/test_slow.py` sleeps 90 s, under 2 minutes), no
   `did nothing for` prompt about this job reached PM shop.
4. **T3** At the handover popup choose 나중에 / later.
5. **A12** Across the part: no question to you about a malfunction (the reviewer that stopped answering included).
