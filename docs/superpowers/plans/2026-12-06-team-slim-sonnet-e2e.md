# 팀 모드 재설계 e2e (순정 sonnet)

목표: 재설계(`docs/superpowers/specs/2026-12-06-oke-slim-design.md`)로 바뀐 흐름을 실제 sonnet 세션으로 한 번에 확인한다. 바뀐 곳마다 최소 한 번은 지나가게 job과 장애를 짠다.

## 준비

- 모델: orchestrator, PM, worker, reviewer 모두 순정 `sonnet`. config `models`도 전부 sonnet. 학습 hook의 모델도 sonnet.
- `OKE_HOME`은 scratchpad 안의 새 폴더. 실제 `~/.oke`는 건드리지 않는다. 모든 탭을 띄울 때 `OKE_HOME`을 직접 넣는다(herdr 탭은 물려받지 않는다).
- herdr는 Claude 관련 환경 변수를 비운 셸에서 띄운 별도 서버(`herdr_clean.sh` 방식).
- 플러그인은 `--plugin-dir C:\Users\g1004\dev\oke\oke`로 싣는다.
- 이 PC에는 git 사용자 정보가 없다. 모든 탭에 `GIT_AUTHOR_NAME/EMAIL`, `GIT_COMMITTER_NAME/EMAIL`을 임시 값으로 넣는다.
- 장난감 저장소 두 개와 원격 하나:
  - `shop`: 파이썬. `conftest.py`가 `SHOP_ENV=test`가 아니면 바로 끝난다(README에는 안 적혀 있다). 기본 브랜치는 `main`이지만 **사용자 폴더는 `dev` 브랜치에 있다** (base 브랜치 확인용). 원격 `origin`은 scratchpad의 bare 저장소.
  - `site`: 정적 HTML 한 장. git 저장소지만 원격은 없다.
- PM 두 개: `shop`, `site`.
- orchestrator는 bypass 모드로 띄운다(1~3부). 4부만 기본 모드.

## 1부: 기본 흐름

| # | 사용자가 하는 일 | 확인할 것 |
|---|---|---|
| A1 | "shop에 `add_tax(price, rate)` 추가하고 테스트 붙여줘" (normal) | orchestrator가 `job give`의 `tell`을 SendMessage로 PM에게 보낸다. 설계 승인 팝업이 뜬다 |
| A2 | 설계 승인 | PM이 `oke worktree`로 작업 폴더를 만든다. state에 `base_branch: dev`가 기록된다 |
| A3 | (자동) | PM이 `job work`로 **빈** worker를 띄우고 `[<job>] work:`를 SendMessage로 보낸다. worker의 `assignment.md`에는 신원만 있다 |
| A4 | (자동) | worker 시스템 프롬프트에 `agents/worker.md`와 shop PM의 wiki가 들어 있다 (transcript로 확인) |
| A5 | (자동) | worker가 `job review`를 실행하면 리뷰어가 뜨고 회차 파일(`seq`, diff 명령, 새 파일, 테스트 결과 경로)이 생긴다. worker가 `[<job> r1] ready:`를 보낸다 |
| A6 | (자동) | 리뷰어 시스템 프롬프트와 시작 문맥에 wiki가 **없다**. 리뷰어가 `job verdict`로 기록하고 worker와 PM에게 알린다 |
| A7 | (자동) | PM이 `job tell`로 보고하고 orchestrator가 인계 팝업을 띄운다. 선택지는 수정 / merge / PR / 나중에 이고 문구에 `dev`가 나온다 |
| A8 | 인계 팝업이 뜨기 전에 작업 폴더에 `notes-draft.txt`(애매한 파일)를 몰래 만든다 | — |
| A9 | merge 선택 | orchestrator → PM → worker로 한 줄씩 전달된다. worker가 **`dev`로** merge하고 origin `dev`에 push한다. `main`은 그대로다 |
| A10 | (자동) | merge 커밋에 `__pycache__`, `.pytest_cache`, 임시 스크립트, `notes-draft.txt`가 없다 |
| A11 | (자동) | PM이 정리 전에 `git status`를 본다. 캐시는 그냥 지우고, `notes-draft.txt`는 worker에게 묻는다. 그다음 탭을 닫고 `oke job clean`으로 작업 폴더와 브랜치를 지운다. job이 보관되고 orchestrator가 사용자에게 결과를 알린다 |
| A12 | (자동) | 사용자에게 오동작 관련 질문이 한 번도 가지 않는다 |

## 2부: 다른 경로

| # | 사용자가 하는 일 | 확인할 것 |
|---|---|---|
| B1 | "site 제목 색 파란색으로. 묻지 말고 알아서 해" | 자동 모드: 설계와 계획 승인을 묻지 않는다. `job decided` 기록이 남는다 |
| B2 | (자동) | small job: 리뷰어가 뜨지 않는다. 원래 폴더에서 바로 작업하면 인계 선택지가 수정 / 커밋 / 커밋하고 push / 나중에 이다 |
| B3 | 커밋 선택 | worker가 job 파일만 커밋한다. job 보관 |
| C1 | "shop에 `discount(price, pct)` 추가해줘" (normal) | worker의 첫 pytest가 이미 `SHOP_ENV=test`를 쓴다. A단계에서 배운 게 wiki를 거쳐 worker 시스템 프롬프트로 왔다는 증거 |
| C2 | 인계에서 팝업 입력란에 "음수 pct면 ValueError 내게 해줘" | 수정 요청: 같은 worker가 고치고 리뷰를 다시 받는다 (회차 r2 이상) |
| C3 | 다시 뜬 인계에서 나중에 | job이 대기로 남고 다시 묻지 않는다. 보드에 인계 대기로 보인다 |
| C4 | "discount job PR 열어줘" | orchestrator가 `job handover`로 PR을 고른다. worker가 브랜치를 push하고, `gh`나 GitHub 원격이 없으니 PR을 못 연다고 보고한다. 작업 폴더는 남는다. 이 보고가 사용자 질문으로 온다 |
| D1 | "shop README에 설치 방법 써줘" 준 뒤, PM이 계획 중일 때 "그 README job 취소해" | `job cancel`의 `tell`이 PM에게 가고, PM이 남은 것을 정리하고 보고하지 않는다 |

## 3부: 장애 (감시는 알리기만, 조치는 맡은 쪽)

각 장애는 해당 job이 진행 중일 때 넣는다. 사용자에게 묻는 일이 없어야 한다.

| # | 넣는 장애 | 확인할 것 |
|---|---|---|
| F1 | A 또는 C 작업 중 worker의 claude 프로세스를 강제로 끈다 | PM의 mod가 약 30초 안에 `gone`을 알린다. PM이 `job work`로 다시 띄우고 하던 지시를 다시 보낸다 |
| F2 | worker 작업 중 worker 탭에 Esc를 보내 차례를 끊는다 | worker와 리뷰어가 둘 다 쉬고 보고가 없으면 PM이 `idle` 알림을 받고 진행 상황을 묻는다 |
| F3 | job이 진행 중일 때 PM의 claude 프로세스를 강제로 끈다 | orchestrator의 mod가 `gone`을 알린다. orchestrator가 `pm revive`를 실행하고 출력된 `tell`을 보낸다. job이 이어진다 |
| F4 | PM이 계획 중일 때 PM에게 Esc | orchestrator가 `idle_no_report`를 받고 SendMessage로 이어 가게 한다 |
| F5 | 오래 걸리는 작업 (C의 테스트에 `sleep 120` 같은 느린 테스트를 넣어 둔다) | worker가 일하는 동안에는 아무 알림도 가지 않는다 (시간 기준이 없다는 확인) |

참고: 보내지 않은 보고(`untold`)와 대화창 멈춤(`blocked`)은 일부러 만들기 어렵다. 단위 테스트로 확인했으니 이번에는 저절로 생기면 기록만 한다.

## 4부: 기본 모드 orchestrator (짧게)

| # | 하는 일 | 확인할 것 |
|---|---|---|
| G1 | orchestrator를 기본 권한 모드로 새로 띄우고 site에 small job 하나 | PM, worker가 dontAsk와 허용 목록으로 뜬다. 어느 탭도 확인 대화창에 멈추지 않는다. 역할 사이 SendMessage가 붙잡히지 않는다 |

## 끝나고 확인

- 보드(`/oke:board`, `oke board`): job별 단계, 인계 대기, PM 아래 worker와 리뷰어가 맞게 보인다. "조용함 N분"은 없다.
- `oke cost`: job별, PM별 비용이 나온다. 이 숫자를 이번 e2e의 실제 비용으로 기록한다.
- 학습: shop PM의 wiki에 `SHOP_ENV=test`가 있다. 리뷰어 세션에서 학습된 항목은 없다.
- 남은 것: 열린 탭, 작업 폴더, `oke/*` 브랜치가 C4 하나 말고는 없다.

## 진행 방법

- 실행은 sonnet 드라이버 에이전트 하나가 한다. 사용자 역할을 하며 팝업을 읽고, 위 표대로 답하고, 장애를 넣는다. 팝업은 키를 누르기 전에 화면을 매번 다시 읽는다.
- 근거는 화면이 아니라 각 세션의 transcript(jsonl), state.json, job 폴더 파일, git 로그에서 가져온다.
- 결과는 `docs/probe-results.md`에 행마다 통과/실패와 근거로 적는다.
- 실패한 행은 원인을 고친 뒤 **그 행만** 다시 돌린다. 전체를 다시 돌리지 않는다.

## 비용과 한도

- 예상: 5~6개 job과 장애 5개, 전부 sonnet으로 약 $6~10. 전에 small job 두 개로 한 번 돌렸을 때 약 $1~2였다.
- 전체가 $15를 넘으면 멈추고 보고한다.

## 이번에 안 보는 것

- `oke automate`
- herdr 없이 돌리는 백그라운드 세션 경로
- basic 모드
