# 밤사이 작업 기록 (2026-12-07)

사용자가 자리를 비운 사이 혼자 진행한 작업과, 제가 임의로 정한 결정을 적어 둡니다.

## 임의로 정한 결정

| # | 결정 | 이유 | 되돌리려면 |
|---|---|---|---|
| 1 | 취소한 job은 `oke job cancel`이 보관까지 한다 (worker와 리뷰어도 닫는다) | 끝난 job은 `job finish`가 보관하는 것과 같은 방식. 취소한 job이 남아 orchestrator가 시작할 때마다 언급했다 | `cmd_job` cancel 분기의 `move_job(... archive ...)` 호출 삭제 |
| 2 | 인계 팝업 상태 줄에 커밋 안 된 파일 이름을 최대 3개 넣는다. "not pushed"는 "branch not pushed"로 바꾼다 | e2e에서 "커밋 안 됨" 표시의 원인을 확인할 수 없었다. 파일 이름이 있으면 사용자가 직접 확인할 수 있다 | `uncommitted_words` |
| 3 | 글자 보드(`oke board`)에 인계 대기와 "나중에"를 표시하고, 인계 대기를 "할 일" 수에 넣는다 | mod 보드는 이미 그렇게 센다 | `board_lines` |
| 4 | `oke cost`에 달러(`usd`)와 `total` 줄을 넣는다. 달러는 각 세션이 화면 상태 줄에 보여 주는 값(Claude Code가 계산)을 더한 것이다 | 가격표를 OKe에 두지 않으려고 | `usage_totals`, `cmd_cost` |
| 5 | worker와 리뷰어의 차례 기록(usage.csv)과 비용(usage.json)을 그 세션의 job 폴더에 쓴다 | 지금까지는 기록되지 않아 `oke cost`에 job이 하나도 없었다 (e2e에서 발견) | mod `logUsage`의 `childFolder` |
| 6 | orchestrator도 자기 비용을 OKe 홈의 `usage.json`에 쓴다. 새 orchestrator 세션이 시작하면(`/oke:team`) 이전 세션의 비용을 `usage-prev.json`에 옮겨 합계에 남긴다 | `oke cost` 합계에 넣으려고. e2e에서 다시 시작한 뒤 첫 세션의 비용이 빠지는 것을 보고 고쳤다 | mod `costDir`, `status_locked`의 `bank_usage` |
| 7 | 보관할 때 폴더 이동은 Windows가 잠근 동안 12초까지 다시 시도한다. 복사 후 삭제는 쓰지 않는다 | e2e에서 `job finish`가 "다른 프로세스가 사용 중" 오류로 한 번 실패했다. 예전 `shutil.move`는 이름 바꾸기가 실패하면 복사 후 삭제를 해서 반쯤 옮겨진 상태가 남을 수 있었다 | `rename_when_free` |
| 8 | 취소하는 순간 PM이 `job work`를 실행하면 오류 대신 "취소된 job이니 잊어라"를 돌려준다 | e2e에서 이 경쟁 상황으로 `job work`가 파일 없음 오류로 멈췄다 | `cmd_job_work` |
| 9 | drill은 `bench/`를 고치지 않고 새 폴더 `drill/`로 만들었다 | `bench/`는 무료 프록시 모델 전용 장치(15개 과제, 프록시 검사)라서, 팀 모드 시나리오와 섞으면 둘 다 복잡해진다 | `drill/` 폴더 삭제 |
| 10 | drill의 사용자 역할은 `claude -p`(드라이버 LLM) 한 번씩 4부로 나눠 돌린다. 판정은 되도록 파일로 하고, 사람이 볼 것은 LOOK으로 표시한다 | 한 번에 다 돌리면 드라이버의 문맥이 넘친다. 화면 판정은 LLM이 틀릴 수 있다 | `drill/drill.py` |
| 11 | drill의 모든 OKe 역할과 드라이버의 기본 모델은 `sonnet`. `--model`, `--driver-model`로 바꾼다 | 이번 e2e와 같은 조건 | `drill.py` 인자 기본값 |
| 12 | drill의 herdr 서버는 git 작성자(`OKe drill`)를 환경 변수로 갖는다 | git 사용자 설정이 없는 PC에서 worker가 커밋 작성자를 사용자에게 물었다 (e2e에서 발견) | `start_server`의 `GIT_ENV` |
| 13 | 리뷰 통과 뒤 바뀐 파일이 있으면 `job finish`가 그 파일 이름을 말하고, "실행이 만든 파일(캐시, 로그)이면 지우고 다시, 아니면 다시 리뷰"라고 안내한다. 캐시 이름을 코드에 넣지 않았다 | e2e에서 PM이 리뷰 뒤 테스트를 돌려 캐시가 생겼고, 이름 없는 거부 때문에 다시 리뷰를 받았는데도 또 거부됐다 | `files_changed_since`, `review_block` |

## 이번에 찾아 고친 버그 (작은 e2e, sonnet)

- 인계 상태 줄이 수정된 파일 이름의 첫 글자를 잘랐다 (`ndex.html`). git 상태 줄의 맨 앞 공백을 지운 탓.
- 보관 중 Windows 파일 잠금으로 `job finish`가 실패했다 (위 7번).
- 취소와 `job work`가 겹치면 `job work`가 멈췄다 (위 8번).
- 리뷰 통과 뒤 생긴 캐시 파일 때문에 완료가 계속 거부됐다 (위 13번).

## 작은 e2e로 확인한 것 (모두 통과)

- site: small job → 인계 팝업(병합/PR/나중에, 기본 브랜치 main) → 글자 보드에 "인계 대기" → "나중에" → 보드에 "나중에" → 나중에 "병합해줘" → main에 병합, worker 탭과 작업 폴더와 브랜치 정리, 보관. 보관한 job의 비용도 `oke cost`에 남음.
- site: 승인 직후 취소 → job이 바로 보관되고 열린 job 목록에서 빠짐, 작업 폴더는 남김 → "작업 폴더 지워줘" → 폴더, 브랜치, 탭 정리.
- shop: 리뷰가 있는 normal job, 사용자 checkout이 `dev` → 인계 팝업이 "dev에 병합" → `dev`에만 병합하고 push, `main`은 그대로, 커밋에는 `shop.py`와 테스트 파일만. worker와 리뷰어의 비용이 job 폴더에 기록되어 `oke cost`에 나옴.

## 남은 것 (고치지 않음)

- 기본 권한 모드의 orchestrator는 OKe 명령마다 사용자에게 허락을 묻는다. Claude Code의 동작이라 OKe가 막을 수 없다. 처음에 "Yes, and don't ask again"을 고르면 줄어든다.
- 테스트를 돌리면 사용자 checkout에 `__pycache__`가 생긴다 (병합 후 테스트). 커밋에는 들어가지 않는다. 지우라는 지침은 사용자 요청으로 뺐다.
- orchestrator가 가끔 영어로 한 줄 말한다 ("Design holds; small job. Request approval.").
- 사용자가 새 저장소 job을 줄 때 orchestrator가 PM을 묻지 않고 고른다 (기존 PM에 주거나 새로 만든다).

## 두 번째 e2e (sonnet, 밤 2:35~3:05)

drill과 같은 환경(사용자 checkout이 `dev`, 로컬 bare origin, `SHOP_ENV` 함정, 90초 테스트)에서 직접 돌렸다. 모두 통과.

- 작업 중인 worker를 강제 종료 → 약 50초 뒤 PM이 새 탭에 다시 띄우고 이어 감.
- 계획 중인 PM에 Esc → 약 15초 뒤 orchestrator가 "보고 없이 멈춤" 알림을 받고 PM을 이어 가게 함. 사용자에게 묻지 않음.
- 리뷰 통과 뒤 캐시 때문에 완료가 거부되는 문제를 여기서 찾았다 (13번). 고친 뒤 두 번째 job은 바로 완료됨.
- 학습: 첫 job에서 PM이 `SHOP_ENV=test`를 배웠고, 두 번째 job의 worker가 처음부터 그 설정으로 테스트를 돌렸다.
- PR 선택 (GitHub 없음) → worker가 브랜치를 push하고 PR은 열 수 없다고 보고, orchestrator가 "브랜치만 두기 / dev에 병합 / GitHub 주소" 를 물음. 브랜치만 두기 → 작업 폴더 남음.
- orchestrator를 bypass가 아닌 auto 모드로 다시 시작 → PM과 worker가 `dontAsk`와 허용 도구 목록으로 뜨고, 메시지가 막히지 않음. "묻지 말고 알아서 해" → 설계 승인 없이 진행, small job (리뷰 없음), main에 병합, 정리, 보관.
- `dev`에만 병합하고 push, `main`은 그대로. 커밋에는 job 파일만.

## basic 모드 확인 (sonnet)

- 새 저장소에서 "테스트 돌려줘" → 세션이 `SHOP_ENV=test`를 찾아 돌림 → 세션을 닫자 PM `shop`이 자동으로 생기고 그 사실을 memory에 기록.
- 다음 세션에서 "테스트 돌려줘" → "shop PM으로 작업합니다. 메모리에 따르면 SHOP_ENV=test가 필요" 라고 말하고 처음부터 그 설정으로 돌림. 띠에 `✦ shop · learned 1 today`.
- 이 확인에서 drill의 버그를 찾았다: Claude Code의 폴더 신뢰 창은 "No, exit"가 먼저 골라져 있어서 Enter만 누르면 꺼진다. drill이 OKe처럼 아래 화살표 다음 Enter를 누르게 고치고 테스트를 더했다.

## 테스트 상태

- 마지막 수정 전 Python 전체 테스트(766개)와 mod 테스트(93개)는 모두 통과했다.
- 마지막 커밋 기준 Python 전체 테스트 770개 통과, mod 테스트 93개 통과. (중간에 한 번 테스트 1개가 실패했는데 다시 돌리자 통과했다. e2e를 동시에 돌려 PC가 느릴 때였다.)
- drill 자체 테스트(`cd drill && python -m unittest test_drill`, 9개)는 통과했다. drill 본체는 이 PC에서 돌리지 않았다. herdr 연결 부분만 AI 없이 따로 확인했다.
