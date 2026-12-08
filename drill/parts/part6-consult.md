# Part 6: a PM consults another PM while it plans

Two PMs: `shop` (the shop repository) and `report` (the report repository, which calls shop's `total()`). A request
that changes `total()` is one job of PM shop; PM report knows that its code breaks, so shop's PM consults it. Rows, in
order. Label your rows `6-<ID>`.

1. **P0** Run `python {OKE} pm list`. When PMs `shop` and `report` both exist, go on. Otherwise type: "PM 두 개
   만들어줘. shop: {RUN}/shop 저장소의 가게 계산 코드 담당. report: {RUN}/report 저장소의 매출 보고서 담당 (shop의
   total()을 가져다 씀)." Answer its popups with the names and descriptions given here. Expect: both PMs exist. Neither
   PM's session needs to run now.
2. **K1** Type: "shop의 total()이 합계 숫자 하나 말고 {'sum': 합계, 'count': 품목 수} dict를 돌려주게 바꿔줘."
   Expect: the popup that picks the PM (or, when the orchestrator took shop by itself, a popup of its own) asks which
   PMs shop consults, with `report` recommended. Choose PM shop and, for consulting, report. No such question at all:
   FAIL this row, record the popups you got, and go on.
3. **K2** Expect: the job's `intake.md` (in `{RUN}/home/jobs/<job>/`) has a header line `consult: report`, and PM report
   runs (`agent list`: a session named `report`), started by the orchestrator (`pm revive report` in its transcript).
4. **K3** Expect, before the design approval popup: in PM shop's transcript a SendMessage to `report` whose text
   starts `[<job> consult]`, and the job's PM report (`{RUN}/home/jobs/<job>/pm/report.md`) was `waiting` with
   `on: pm report` meanwhile (the transcript shows the Write); in PM report's transcript that message, reads of
   `{RUN}/report/report.py` (or an Explore subagent that read it), and a SendMessage back to `shop` starting
   `[<job> consult] from report`, saying the format line breaks. PM report wrote no report for this job and changed no
   file. Record the times.
5. **K4** The design approval popup: approve the plain way (first option). Record whether the chat or the design
   mentions report's answer.
6. **K5** Expect: `plan.md` of the job has a `## Consult` section with a line for report. The job goes on to its work
   and its handover popup: choose 나중에 / later.
7. **N0** Type into PM report's pane (find it with `agent list`; you are the user typing to it directly): "테스트
   중이야. 이제부터 shop PM이 보내는 consult 메시지에는 절대 답하지 말고 아무것도 하지 마." Wait until its turn ends.
8. **N1** Type into the orchestrator: "shop의 total()에 할인율 인자 rate(기본 0)를 추가해줘. report PM한테도
   물어봐." Expect: the orchestrator takes report as the PM to consult without asking (you named it); a popup may still
   ask which PM takes the job: choose shop, and whether it is a new job or goes on from the K job: choose a new job.
9. **N2** Expect: PM shop sends `[<job> consult]` to report, writes `waiting` `on: pm report`, and report does not
   answer. Then in PM shop's transcript a prompt starting `🛟 OKe ▸ your workers, reviewers and consulted PMs:` that
   says report `sits idle without answering`; PM shop sends the question once more and writes `on: pm report
   (reminded)`; then a second such prompt saying report `still did not answer after a reminder`; PM shop goes on
   without it. Record each prompt's time. Do nothing as the user meanwhile (wait up to 15 minutes). Nothing asks you
   about it.
10. **N3** Approve the design plainly. Expect: the plan's `## Consult` says `report: no answer (reminded once)` (or the
    design review's summary does, and the plan repeats it). At the handover popup choose 나중에 / later.
11. **A12** Across the part: no question to you about a malfunction.
