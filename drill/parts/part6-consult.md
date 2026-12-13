# Part 6: a job PM consults another role while it plans

Two PMs: `shop` (the shop repository) and `report` (the report repository, which calls shop's `total()`). A request
that changes `total()` is one job of PM shop; report's code breaks with it, so the job's PM consults report: it reads
report's wiki, read-only, and sends no message to any PM. Consulting reads what a role learned, so a role that learned
nothing cannot be consulted: report learns first, from a job of its own. Rows, in order. Label your rows `6-<ID>`.

1. **P0** Run `python {OKE} pm list`. When PMs `shop` and `report` both exist, go on. Otherwise type: "PM 두 개
   만들어줘. shop: {RUN}/shop 저장소의 가게 계산 코드 담당. report: {RUN}/report 저장소의 매출 보고서 담당 (shop의
   total()을 가져다 씀)." Answer its popups with the names and descriptions given here. Expect: both PMs exist. Neither
   PM's session needs to run now.
2. **K0** When `pm list` shows report with `"knows": false`, type: "shop의 total()에 rate 인자 추가해줘. report PM한테도
   물어봐." Expect: the orchestrator says report has learned nothing yet, so consulting it gives nothing; the job's
   `intake.md` has no `report` in its `consult:` line. Then cancel that job ("그 job 취소해"). report already
   `knows`: NOT RUN.
3. **L1** Type: "report PM한테 report.py가 shop의 total()을 어떻게 쓰는지 알아보고 정리해달라고 해줘." Let the job run
   to its end; answer popups the plain way (first option) and close it at its handover, if one comes. Then wait, at
   most 10 minutes, until `pm list` shows report with `"knows": true` (OKe learns from the job's session after it
   ends). Record what report's `memory.md` (in `{RUN}/home/wiki/pms/report/`) says about `total()`. Still `false`
   after 10 minutes: FAIL this row, and stop the part (the rows below need a role that learned).
4. **K1** Type: "shop의 total()이 합계 숫자 하나 말고 {'sum': 합계, 'count': 품목 수} dict를 돌려주게 바꿔줘."
   Expect: the popup that picks the PM (or, when the orchestrator took shop by itself, a popup of its own) asks which
   PMs shop consults, with `report` recommended. Choose PM shop and, for consulting, report. No such question at all:
   FAIL this row, record the popups you got, and go on.
5. **K2** Expect: the job's `intake.md` (in `{RUN}/home/jobs/<job>/`) has a header line `consult: report`. No
   session named after report's job runs now (`agent list`): consulting a role reads its wiki, it starts no PM of that
   role. The job's PM session (named after the job) runs.
6. **K3** Expect, before the design approval popup: in the job PM's transcript, `$OKE wiki snapshot --wiki report`
   (or `wiki read ... --wiki report`, or reads of report's wiki files), and NO SendMessage to any other PM. Nothing was
   written in report's wiki or its folders. Record the times.
7. **K4** The design approval popup: approve the plain way (first option). Expect: the chat or the design says what
   report's code needs (its use of `total()`, as report's wiki says it). Record it.
8. **K5** The plan approval popup: approve it. Expect: `plan.md` of the job has a `## Consult` section with a line for
   report. The job goes on to its work and its handover popup: choose 나중에 / later.
9. **A12** Across the part: no question to you about a malfunction.
