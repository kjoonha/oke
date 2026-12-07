# OKe 재설계: 일은 각 역할이 하고, OKe는 job 기록과 세션 관리를 맡는다

상태: 설계, 확정 전. 2026-12-06 대화에서 정한 내용을 모은 문서다.
이 문서가 오늘 앞서 쓴 인계 설계 문서를 대신한다.

## 왜 바꾸나

지금 OKe는 각 역할이 해야 할 일을 조금씩 떼어 가졌다.

- **orchestrator의 일**: PM 재촉, 대기 항목 질문 띄우기
- **PM의 일**: 작업 폴더 정리와 남은 파일 판별, worker 첫 지시문 쓰기
- **worker의 일**: 리뷰 요청문 쓰기
- **전달**: 모든 메시지를 메일함 파일과 mod 타이머로 전달

일이 두 곳에 나뉘어 있으니, 그 경계마다 규칙이 생겼다. 입력창 검사, 회색 추천 문구 끄기, 캐시 파일 이름 하드코딩, 인계 지시문, 대비책 위의 대비책 같은 것들이다. 이 규칙들이 OKe를 이해하기 어렵게 만들었다.

전제: 모델은 지침만으로 절차를 따를 만큼 똑똑하다. 판단이 필요한 일은 역할이 하고, OKe는 기록과 세션 관리처럼 정해진 일을 맡는다.

## 원칙

1. **OKe의 역할**
   - **job과 PM 기록**: job 만들기, 설계, 계획, 결정 기록, 자동 모드, 단계, 리뷰 통과 확인, PM 관리, wiki 메모. 지금처럼 `oke` 명령과 상태 파일로 한다.
   - **세션 띄우기와 신원 등록**: 세션을 띄울 때 "PM X의 job Y의 worker"인지 등록한다. 역할별 도구 목록도 여기서 정한다.
   - **감시와 알림**: 세션이 죽거나 멈추면 알아채서 그 세션을 맡은 쪽에 알린다. 조치는 하지 않는다.
   - **학습, 보드, 비용**: Claude Code hook과 화면 기능이 있어야 하는 일
2. 판단이 필요한 일(남은 파일 판별, merge 처리, 리뷰 요청 내용, 이상 조치)은 역할의 지침에 둔다.
3. 역할 사이의 말은 전부 **SendMessage**로 한다.
4. 문제를 알아채는 건 OKe, 조치하는 건 그 세션을 맡은 쪽이다. PM의 문제는 orchestrator가, worker와 reviewer의 문제는 PM이 맡는다.
5. 역할의 오동작은 사용자에게 묻지 않는다. 맡은 쪽이 스스로 처리한다.

## 역할

| 역할 | 하는 일 |
|---|---|
| **orchestrator** | 사용자와 대화하며 설계를 정한다. job과 PM을 `oke` 명령으로 기록한다. PM에게 job을 준다. OKe가 PM 이상을 알리면 조치한다. 인계 선택지를 묻고 사용자의 선택을 PM에게 전한다 |
| **PM** | 계획을 세워 기록한다. worktree를 만든다. worker를 띄우고 일을 준다. OKe가 worker나 reviewer 이상을 알리면 조치한다. 보고를 확인해 orchestrator에게 전한다. 인계 선택을 worker에게 넘긴다. 작업 폴더를 정리하고 job을 보관한다 |
| **worker** | 작업과 테스트를 한다. 리뷰 요청문을 쓰고 리뷰어를 띄운다. 인계 선택(merge, PR)을 직접 처리한다 |
| **reviewer** | 읽기만 하며 비판적으로 리뷰한다. 결과를 OKe에 기록하고 worker와 PM에게 보낸다 |
| **OKe** | 아래 "OKe에 남는 것"만 한다 |

## OKe에 남는 것

### 1. job과 PM 기록 (지금 명령을 그대로 둔다)

| 명령 | 하는 일 |
|---|---|
| `oke job new`, `design`, `approve`, `planned`, `decided`, `auto` | job 폴더와 기록을 만들고, 설계, 승인, 계획, 결정, 자동 모드를 기록한다. 내용(`intake.md`, `design.md`, `plan.md`)은 지금처럼 에이전트가 쓴다 |
| `oke job phase`, `finish`, `archive`, `cancel`, `dismiss` | 단계를 바꾼다. `finish`는 지금처럼 최신 리뷰가 통과일 때만 완료로 받는다 |
| `oke job verdict` | 리뷰어가 라운드마다 결과를 기록한다. `finish`가 이걸 본다 |
| `oke job worked` | worker가 작업 보고를 기록한다 |
| `oke pm add`, `soul`, `rename`, `remove`, `list`, `export`, `import` | PM 관리 |
| `oke wiki memory add`, `patch`, `remove`, `read`, `write`, `archive`, `pin` | wiki 쓰기. 글자 수 제한, 중복 검사, 위험 문구 검사를 지금처럼 한다 |

- 상태 파일(`state.json`)은 남는다. 보드도 지금처럼 그걸 읽는다.
- 상태 파일을 직접 고치지 못하게 막는 hook도 남긴다.

### 2. 세션 명령 (모든 역할이 쓴다)

> **바뀐 결정 (2026-12-06, A안):** `oke start`, `ps`, `screen`, `close`, `keys`는 만들지 않는다. worker는 `oke job work <job>`, 리뷰어는 `oke job review <job>`, PM은 지금처럼 띄운다. 이 명령들은 빈 세션을 띄우고 job 기록(단계, 탭)과 리뷰 회차 파일(seq, 볼 위치)만 만든다. 역할 규칙(`agents/worker.md`, `agents/reviewer.md`)은 시스템 프롬프트로 들어가고, worker는 wiki도 함께 받는다. 첫 일은 띄운 쪽이 SendMessage로 보낸다(PM → worker `[<job>] work:`, worker → 리뷰어 `[<job> rN] ready: <회차 파일>` + 바꾼 것, 돌린 테스트, 중점적으로 볼 곳). 탭 보기, 닫기, 키 보내기는 에이전트가 herdr로 직접 한다. 아래 문서의 `oke start <이름> --resume`은 `job work`/`job review`를 다시 부르는 것으로 읽는다.

| 명령 | 하는 일 |
|---|---|
| `oke start <이름> --role <pm\|worker\|reviewer> --cwd <폴더> [--model] [--tools] [--resume]` | 빈 Claude 세션을 herdr 탭으로 띄운다. 탭 위치 정하기, 설정 파일, 권한 모드, 역할별 도구 목록, 이름, 폴더 신뢰 대화창 응답, 재시도를 맡는다. 첫 지시는 띄운 쪽이 SendMessage로 보낸다 |
| `oke ps` | 세션 목록. 이름, 살아 있는지, 일하는 중인지, 대화창에 멈췄는지 |
| `oke screen <이름>` | 그 세션 화면의 마지막 줄들 |
| `oke close <이름>` / `oke close --cwd <폴더>` | 탭 닫기. 폴더 기준으로 닫으면 그 폴더에 있는 OKe 탭을 모두 닫는다. 윈도우에서 폴더를 지우기 전에 쓴다 |
| `oke keys <이름> <키>` | 대화창에 키 보내기 (예: 폴더 신뢰 대화창) |

- **권한 모드는 모든 세션이 같다.** `oke start`는 띄우는 세션의 권한 모드(기본, bypassPermissions, dontAsk)를 그대로 쓴다. 따로 설정하는 값은 없다. Claude Code는 권한 모드가 다른 세션 사이의 SendMessage를 사용자가 승인할 때까지 붙잡기 때문이다.
- **역할별 도구 목록**은 지금처럼 실행 옵션(`--tools`)으로 준다. 지침으로만 제한하면 도구 설명이 컨텍스트에 그대로 들어가 토큰이 줄지 않는다. 2026-12-04 측정으로 가벼운 PM이 21.8k, 전부 넣은 PM이 41.4k 토큰으로 시작했다. 띄우는 쪽이 job에 필요한 도구를 `--tools`로 더한다.
- **신원 등록**: `oke start`는 세션 환경 변수로 `OKE_HOME`, `OKE_PM`, `OKE_JOB`, `OKE_ROLE`을 넣는다. hook(학습, 비용), 감시, 보드는 이 값으로 세션이 누구인지 안다. herdr 탭은 띄운 쪽의 환경을 물려받지 않아서, 넣어 주지 않으면 hook이 엉뚱한 곳을 본다.
- **역할 지침**은 시스템 프롬프트로 넣는다. PM은 지금처럼 PM 스킬과 고정 지시(wiki 요약 포함)를 넣는다. worker는 그 PM의 wiki 요약을 넣는다(세션 시작 hook으로 넣지 않는다). 리뷰어는 `agents/reviewer.md`만 넣고 **wiki는 넣지 않는다**(시작 hook도 넣지 않는다). 남의 기억 없이 코드만 보고 판단하게 하려는 것이다.
- herdr가 없을 때(백그라운드 세션)도 같은 명령이 같은 일을 한다.

### 3. 감시와 알림

각 역할의 mod가 10초마다 자기가 맡은 세션을 `oke ps`로 확인한다. 이상이 있으면 그 역할의 차례가 끝난 뒤 한 줄로 알린다. 알림은 입력창에 타이핑하지 않고 별도로 제출한다. 그래서 사용자가 쓰던 글과 섞이지 않는다.

| 감시하는 mod | 대상 | 알리는 것 |
|---|---|---|
| orchestrator의 mod | PM | 세션이 죽었다 / 대화창에 멈췄다 / 진행 중인 job이 있는데 보고 없이 차례를 끝내고 쉬고 있다 |
| PM의 mod | 그 PM의 worker와 reviewer | 같다 |

- **시간으로 판단하지 않는다.** 오래 걸리는 작업과 멈춘 세션은 시간만으로는 구별할 수 없다. 세션이 일하는 중(도구 실행 중 포함)이면 아무리 오래 걸려도 알리지 않는다.
- "보고 없이 쉬고 있다"는 세션 상태로 판단한다. 시간은 보지 않는다. 그 세션의 차례가 끝나 쉬고 있는데, 맡은 job이 진행 중이고, 받은 일 이후로 보고가 없는 경우다. 보고를 깜빡한 채 쉬면 아무도 깨우지 않아 job이 멈추기 때문에 알린다.
- 같은 이상은 한 번만 알린다. 조치한 뒤 다시 생기면 다시 알린다.
- OKe는 알리기만 한다. 다시 띄우기, 재촉, 보고 대신 보내기는 하지 않는다.

> **4단계에서 정한 것 (2026-12-06):**
> - 메일함, 메일 넣기(mod와 herdr 대체 경로), 입력창 검사, 회색 추천 문구 끄기, `oke send`, `take-mail`, 재촉, PM 보고 대신 보내기(`job tell --flush`), orchestrator 메일함을 없앴다. `job give`, `job cancel`, `pm revive`는 보낼 메시지를 `tell`로 출력하고, orchestrator가 SendMessage로 보낸다.
> - PM이 보고서를 쓰고 `job tell`을 안 하면(깜빡했거나 orchestrator 세션에 이름이 없으면) job이 조용히 멈춘다. 그래서 "보고 없이 쉬고 있음" 감시에 한 줄을 더했다: PM이 쉬고 있는데(세 번 연속 확인) 아직 orchestrator에게 안 간 보고서가 있으면 OKe가 그 보고를 orchestrator에게 한 번 전한다. 시간(예전의 2분)은 보지 않는다.
> - 같은 이상은 mod가 10초 간격으로 세 번 연속 볼 때만 알린다(한 번 못 읽은 것은 죽음이 아니다).
> - PM의 mod가 받는 것: `oke tick`의 `children`. worker나 reviewer가 죽음 / 대화창에 멈춤 / 둘 다 쉬고 있는데 마지막 `job work` 이후 worker 보고가 없음.
> - PM이 대화창에 멈추면 orchestrator가 화면을 보고 직접 키로 답한다(자기 폴더의 신뢰 대화창은 승인). 사용자에게 묻지 않는다.

> **정리하며 정한 것 (2026-12-07):**
> - orchestrator의 PM 감시도 PM의 mod와 같은 방식이 됐다. PM마다 띄우던 `oke wait` 프로세스(최대 9분, 시간 기준 30초 유예 포함)를 없앴다. `oke tick`이 `pms`로 PM마다 한 번 본 결과를 주고, mod가 같은 이상을 정해진 횟수만큼 연속으로 보면 `oke alert`를 부른다. `oke alert`가 보고 전달, 경고 횟수, 죽음과 대화창 기록을 하고 orchestrator에게 갈 줄을 돌려준다. 보통 세 번, 대화창은 두 번이다. worker 일을 PM이 처리하지 않는 경우(`unheard`)는 PM의 mod가 먼저 알릴 수 있도록 아홉 번이다.
> - 사용자 결정을 기다리는 항목이 남은 채 orchestrator가 차례를 끝내면 OKe가 한 번 다시 알린다. 이 재알림은 남긴다. orchestrator가 사용자에게 묻는 것을 잊으면 job이 조용히 멈추고, 이를 막는 비용이 작기 때문이다. 같은 항목은 한 번만 알리고, 사용자가 팝업을 닫았으면 알리지 않는다.

### 4. 학습
- 세션 시작 hook이 wiki 요약을 넣는다.
- 세션 종료 hook과 압축 직전 hook이 배운 것을 wiki에 기록한다.
- 오래된 페이지는 학습 hook이 보관한다.
- 기본 모드(세션 하나가 PM 역할)도 그대로 둔다.

### 5. 보드
- 상태 파일과 `oke ps`를 읽어 그린다.

### 6. 비용
- 매 turn의 토큰을 기록하는 hook과 `oke cost`.

### 손대지 않는 것
`oke automate`: 정해진 시간에 세션을 실행하는 별도 기능이라 이번 범위에 넣지 않는다.

## 흐름

### 시작부터 완료까지
1. **설계**: orchestrator가 `oke job new`로 job을 만들고, 사용자와 설계를 정해 `design.md`를 쓴 뒤 `oke job design`, `oke job approve`로 기록한다.
2. **job 넘기기**: orchestrator가 PM에게 SendMessage를 보낸다: "job <job>: jobs/<job>/design.md를 읽고 계획해라". PM이 없으면 `oke start`로 띄운 뒤 보낸다.
3. **계획**: PM이 `plan.md`를 쓰고 `oke job planned`로 기록한다.
   - git 저장소면 `git worktree add`로 브랜치 `oke/<job>`과 작업 폴더를 만든다.
   - base 브랜치는 사용자 폴더에 그때 체크아웃된 브랜치이고, `plan.md`에 적는다.
   - 계획 승인이 필요하면 orchestrator를 거쳐 사용자에게 묻는다.
4. **작업**: PM이 `oke start <job> --role worker --cwd <작업 폴더>`로 worker를 띄우고, SendMessage로 일을 준다.
5. **worker**: 작업하고, 테스트하고, `oke job worked`로 보고를 기록한다.
6. **리뷰**: worker가 `oke start <job>-rv --role reviewer --cwd <작업 폴더>`로 리뷰어를 띄우고, SendMessage로 리뷰를 요청한다.
   - 요청에는 볼 범위(`git diff <시작 커밋>`), 작업 보고 위치, 계획 위치를 담는다.
   - diff 본문은 넣지 않는다. 리뷰어가 직접 본다.
7. **리뷰 라운드**: 리뷰어가 `oke job verdict`로 결과를 기록하고 worker에게 SendMessage로 알린다. 지적이 있으면 worker가 고치고 다시 요청한다. 3라운드 안에 통과하지 못하면 리뷰어가 PM에게 알린다.
8. **완료**: 리뷰가 통과하면 리뷰어가 PM에게 알린다. PM이 보고와 리뷰를 확인하고 orchestrator에게 보고한다. orchestrator가 `oke job finish`를 부른다. OKe는 최신 리뷰가 통과일 때만 받고, job은 인계 대기가 된다.

### 인계
9. orchestrator가 사용자에게 묻는다. 상태 한 줄은 브랜치, base 브랜치, 커밋 여부, push 여부다.
   - worktree job: **merge / PR / 나중에**
   - 원래 폴더에서 한 job: **커밋 / 커밋하고 push / 나중에**
   - 팝업 입력칸에 쓴 글은 수정 요청이다.
10. orchestrator가 사용자의 선택을 PM에게 SendMessage로 보낸다. PM은 그 말을 한 줄 그대로 worker에게 넘긴다. worker 세션이 꺼져 있으면 `oke start <job> --resume`으로 다시 띄운 뒤 넘긴다. worker를 다시 띄우고, 처리 중 이상에 조치하고, 끝난 뒤 정리하는 쪽이 PM이라서 PM을 거친다.
11. **worker가 알아서 처리한다.** 지침은 이렇다.
    - 커밋할 파일은 `git status`를 보고 판단한다. 캐시, 로그, 빌드 결과물 같은 부산물과, 작업 중에 잠깐 쓴 스크립트나 메모 같은 임시 파일은 커밋하지 않는다. 커밋하는 건 job의 결과물뿐이다.
    - merge는 `plan.md`의 base 브랜치로 한다. main이 아니다.
    - merge로 남의 변경이 들어왔으면 테스트를 다시 돌린다. 그대로면 생략해도 된다. 판단은 worker가 한다.
    - 충돌, 사용자 폴더의 변경과 겹침, push 거부가 생기면 멈추고, 선택지를 담아 PM에게 보고한다. PM은 orchestrator에게, orchestrator는 사용자에게 전한다.
    - 끝나면 PM에게 보고한다. 결과는 merge 커밋이나 PR 주소다.
12. **정리는 PM이 한다.** 탭을 닫기 전에 작업 폴더부터 확인한다. 남은 파일을 누가 만들었는지 아는 worker가 아직 살아 있을 때 물어보기 위해서다.
    1. `git -C <작업 폴더> status --porcelain --untracked-files=all`로 커밋 안 된 파일을 본다. 없으면 3번으로 간다.
    2. 남은 파일을 나눈다.
       - **명백한 부산물**(캐시, 빌드 결과물, 테스트 로그)은 지운다.
       - **애매한 파일**은 worker에게 SendMessage로 묻는다: "이 파일들은 무엇인가: 지워도 되나 / 작업에 빠진 것인가".
         - 지워도 된다: 지운다.
         - 작업에 빠진 것: worker가 커밋하고 base 브랜치에 다시 반영한다. 끝나면 1번부터 다시 한다.
         - worker도 모른다(사용자가 직접 넣은 파일일 수 있음): orchestrator를 거쳐 사용자에게 묻는다.
    3. `oke close --cwd <작업 폴더>`로 worker 탭과 reviewer 탭을 닫는다.
    4. `git worktree remove`(force 없이)를 실행하고 브랜치를 지운다. 이 사이에 닫히던 프로세스가 파일을 새로 썼으면 git이 거부한다. 그 파일도 2번처럼 판단한다. worker는 이미 닫혔으니 애매하면 orchestrator를 거쳐 묻는다.
    5. `oke job archive`로 job을 보관하고 orchestrator에게 완료를 알린다.
    6. PR을 골랐으면 작업 폴더는 PR이 merge될 때까지 남긴다.
13. **나중에**: job은 인계 대기로 남는다. 사용자가 다시 꺼낼 때 9번부터 한다.

### 문제가 생겼을 때
- **받는 쪽이 죽었을 때**: SendMessage가 실패하면 보낸 쪽이 `oke start <이름> --resume`으로 다시 띄우고 같은 말을 다시 보낸다.
  - orchestrator → PM: orchestrator가 다시 띄운다.
  - PM → worker: PM이 다시 띄운다.
- **OKe가 이상을 알리면, 맡은 쪽이 사용자에게 묻지 않고 처리한다.** PM 이상은 orchestrator가, worker와 reviewer 이상은 PM이 맡는다.
  - 죽었다: `oke start <이름> --resume`으로 다시 띄우고, 하던 말을 다시 보낸다.
  - 대화창에 멈췄다: `oke screen`으로 보고 `oke keys`로 답한다. 답할 수 없는 대화창이면 세션을 닫고 다시 띄운다.
  - 보고 없이 쉬고 있다: SendMessage로 "job <job> 어디까지 했나, 보고해라"를 보낸다.
  - 같은 세션을 다시 띄워도 세 번 연속 같은 이상이 나면, 그 job을 실패로 보고 맡은 쪽의 윗선에 보고한다. PM은 orchestrator에게 보고하고, orchestrator는 사용자에게 job 실패를 알린다. 이건 오동작을 묻는 게 아니라 결과를 알리는 것이다.

## 덜어내는 것

| 지금 OKe가 하는 일 | 앞으로 |
|---|---|
| job을 PM에게 넘기기, 메일함, 보내기, 대기, 주기 점검, 메일 넣기, 대기 목록 | SendMessage |
| 입력창 검사, 회색 추천 문구 끄기 | 없어진다. Claude Code가 SendMessage 전달 시점을 맡는다 |
| PM 재촉("job X 계속해"), 보내지 않은 보고 대신 보내기 | 없어진다. OKe는 "보고 없이 쉬고 있다"고 알리기만 하고, 맡은 쪽이 묻는다 |
| 시간 기준 "조용함" 표시 | 없어진다. 세션 상태로만 판단한다 |
| 죽거나 멈춘 PM 알림 (orchestrator만) | 남긴다. 단 대상을 넓힌다: orchestrator의 mod는 PM을, PM의 mod는 worker와 reviewer를 본다 |
| 사용자가 PM에게 직접 한 말을 orchestrator에게 올리기 | PM이 `oke job note`로 기록하고 최종 보고에 적는다 |
| worker와 reviewer 띄우기 + 첫 지시문 조립 | `oke start`(빈 세션)와 띄운 쪽의 SendMessage |
| 리뷰 요청문 조립 (diff, 새 파일, 테스트 결과) | worker가 범위를 적어 보내고, 리뷰어가 직접 읽는다 |
| 리뷰어 규칙을 리뷰 요청 파일에 적어 넣기 | 리뷰어 세션이 `agents/reviewer.md`를 시스템 프롬프트로 읽는다. 규칙이 한 곳에만 있다 |
| 인계 선택지 계산, 인계 지시문, 다시 열기 | orchestrator 지침(선택지 3개)과 worker 지침(처리 방법) |
| OKe의 작업 폴더와 브랜치 정리, 남은 파일 판별 | PM이 직접 한다. 탭 닫기만 `oke close`, 보관 기록은 `oke job archive` |
| 세션 ID를 PM에 묶어 상태 파일에 기록 | `oke start`가 환경 변수(`OKE_PM`, `OKE_JOB`, `OKE_ROLE`)로 넣는다 |
| OKe의 worktree 만들기 | PM이 `git worktree add`. 탭 위치는 `oke start`가 정한다 |
| 권한 모드 계산, 허용할 MCP 서버 목록 | `oke start`는 띄우는 쪽의 권한 모드와 사용자 설정을 그대로 쓴다 |
| 위험한 git 차단 hook | 없앤다. 모델이 판단한다. 막고 싶으면 사용자가 Claude Code 설정의 deny 규칙을 쓴다 |
| worker 지침의 "캐시를 지워라" | 없앤다. 커밋할 때 worker가, 정리할 때 PM이 판단한다 |

## 순서

각 단계가 끝날 때마다 테스트가 통과하고 동작하는 상태로 커밋한다.

1. **인계와 정리**: 선택지 3개, worker가 처리, PM이 정리, base 브랜치 기록, 캐시 지침 삭제. (지금 당장 문제인 "main으로 잘못 merge"를 먼저 없앤다)
2. **리뷰**: worker가 리뷰어를 띄우고 요청을 보낸다. 리뷰어는 `agents/reviewer.md`를 읽는다. 리뷰 요청문 조립을 삭제한다.
3. **(A안으로 바뀜: 위 2절의 결정)** ~~`oke start`, `ps`, `screen`, `close`, `keys`~~: 빈 세션 띄우기로 정리한다. 역할별 도구 목록과 신원 환경 변수를 넣는다. worker, 리뷰어, PM 띄우기를 여기로 옮긴다.
4. **통신과 감시**: orchestrator → PM을 SendMessage로 바꾼다. 메일함, mod의 메일 넣기, 입력창 검사, 추천 문구 끄기, 재촉, 대신 보내기, 시간 기준 조용함을 삭제한다. mod의 감시를 "맡은 세션을 보고 알리기만"으로 줄이고 PM의 mod에도 둔다. orchestrator와 PM 지침에 조치 방법을 넣는다.
5. **나머지 삭제**: 권한과 MCP 계산, 위험한 git 차단 hook, OKe의 worktree 정리 코드. 남은 테스트를 정리한다.

> **5단계에서 정한 것 (2026-12-06):**
> - 위험한 git 차단(mod의 검사와 실행 옵션의 deny 규칙)과 시간 기준 "조용함" 표시(`quiet_minutes`)를 없앴다. 사용자 설정의 deny 규칙은 그대로 따른다.
> - **권한과 MCP 계산은 남긴다.** 띄우는 쪽이 bypass가 아니면 dontAsk와 허용 목록으로 띄운다. 기본 모드를 그대로 물려주면 아무도 보지 않는 탭에서 worker가 확인 대화창마다 멈추기 때문이다.
> - **worktree 만들기와 정리는 OKe 명령(`oke worktree`, `oke job clean`)으로 남긴다.** base 브랜치 기록, 보드, 정리가 이 기록을 쓴다.
> - 이 재설계로 쓰이지 않게 된 함수와 상수를 지웠다.

## 받아들이는 위험
- 위험한 git 명령을 막는 장치가 없다. 필요하면 사용자 설정의 deny 규칙을 쓴다.
- 지금 진행 중인 job은 새 방식으로 옮기지 않는다. 바꾸기 전에 끝내거나 취소한다.

## 정한 것

- worker는 wiki 요약을 시스템 프롬프트로 받는다. 리뷰어는 wiki를 받지 않는다.
- e2e 테스트는 단계마다 하지 않고, 모든 단계가 끝난 뒤 한 번에 한다. 단계마다 단위 테스트는 통과시킨다.
- 작업 중 문서에 없는 새 기능이 필요하면 사용자 승인을 받는다.

- job 기록(만들기, 설계, 계획, 결정, 자동 모드, 단계), 리뷰 통과 확인, wiki 메모 명령, PM 관리 명령은 OKe에 남긴다.
- 인계 선택은 orchestrator → PM → worker로 전한다.
- 새 세션의 권한 모드는 띄우는 세션을 따른다. 설정 값은 없다.
- 역할별 도구 제한은 `oke start`의 실행 옵션으로 한다(토큰 절약).
- 감시는 OKe(각 역할의 mod)가 하고 알리기만 한다. 시간으로 판단하지 않는다. 조치는 맡은 쪽이 하고, 오동작은 사용자에게 묻지 않는다.
