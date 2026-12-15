# 새 OKe: 오케스트레이션 재설계 (handoff)

2026-12-16. 이전 세션(설계 논의)에서 정한 것만 담는다. 버린 안(팀 모드 개선안 A, 엔진 안 C, 서버 데몬, Codex 연동)은 여기에 다시 꺼내지 않는다. 배경 보고서는 맨 아래 "참고".

다음 세션이 할 일: 이 문서를 읽고 superpowers 흐름(brainstorming → writing-plans)으로 "열린 질문"부터 사용자와 정한 뒤 구현 계획을 쓴다.

## 1. 왜 바꾸나

사용자는 원래 herdr에 Claude Code 세션 여러 개를 띄우고 직접 관리했다. 관리에는 두 종류가 있다.

- 기계적인 것: "리뷰해", "커밋해", "merge해"
- 판단: "이 방향으로 다시 해봐", "코드 여기 틀렸다"

세션이 많아지면 이 관리가 힘들어서 OKe를 만들었다. 그런데 지금 팀 모드(orchestrator → job PM → worker/reviewer subagent, 단계 관문, 판정 기록)는:

- 무겁다. 작은 normal 작업 하나에 모델 응답 75번, 세션 사이 메시지 8번, 팝업 3번이 들었다(실측, 2026-12-13~14 drill). 대부분 일이 아니라 일을 주고받고 기록하는 데 쓰였다.
- 유연하지 않다. 정해진 틀이 사용자의 판단보다 위에 있다. 예: reviewer가 사소한 지적으로 verdict pass를 끝까지 안 줘서 사용자가 넘을 방법이 없었다.

교훈: 비싼 건 에이전트가 아니라 **한 마디가 맥락 가진 세션에 닿기까지의 경로**다. "커밋해"를 코드로 바꾸는 것도 답이 아니다. 워크트리에 캐시 파일이 끼어 있으면 코드는 못 거르지만 작업한 세션은 한 마디로 처리한다.

## 2. 정해진 것

### 2.1 OKe의 정체성

- OKe는 **오케스트레이션만** 한다. 사람이 herdr에서 세션을 다루던 방식을 그대로 자동화한다.
- 메모리(역할별 학습·규칙·검색, 예전 basic mode)는 **claudentity**라는 별도 플러그인으로 분리했다: https://github.com/kjoonha/claudentity (public, MIT). 두 플러그인은 **서로 완전히 독립**이다.
  - OKe는 claudentity를 import하지 않고, 그 데이터(`~/.claudentity`)를 읽지 않으며, 그 존재를 가정하지 않는다.
  - 둘 다 설치되면 작업 세션은 claudentity가 알아서 identity 메모리를 붙인다. OKe는 아무것도 하지 않는다.
  - claudentity 문서에도 OKe 언급이 없다. OKe 문서도 claudentity에 기대지 않는다(설치 안내에서 "함께 쓰면 좋다" 정도 언급은 열린 질문).
- 지금 OKe 저장소의 메모리 코드(`basic.py`, `learn.py`, `wiki.py`, `recall.py`, `embed.py`, `setup_embed.py`, `prov.py`, `files.py`, `/oke:memory`, `/oke:hire`, 학습 hook)는 **새 OKe를 만들 때 지운다**. 그 전까지는 그대로 둔다.

### 2.2 작업 세션: 사람이 띄우듯 띄운다

- 작업 하나 = 오래 사는 **일반 Claude Code 세션 하나**. PM 계층, worker/reviewer를 띄워 주는 관리 세션은 없다.
- orchestrator(또는 보드)는 사람이 하던 것까지만 한다: 알맞은 경로를 정하고, worktree를 만들고, 그 자리 herdr 탭에서 `claude`를 띄워 첫 지시를 넣는다.
- 세션은 작업, 테스트, 리뷰 subagent, 커밋, merge까지 **자기 맥락으로** 한다. 사용자는 언제든 그 탭에 직접 말할 수 있다.
- 배치 위치(어느 herdr space/탭)는 지금 규칙을 그대로 쓴다: `runtime_herdr.py:614` `place_for_job_pm`, `:675` `repo_space`.
  - 새 worktree → 그 worktree의 space(저장소 space 아래). 이미 열린 worktree → 그 space. 저장소 그 자리 → 저장소 space. 일반 폴더 → 그 폴더 pane의 space, 없으면 부른 쪽. 폴더 없음 → 부른 쪽.
  - 탭은 `--no-focus`.
- 세션 식별: 띄울 때 `--session-id <uuid>`와 `--name <작업>`을 정하고 상태 파일에 pane·세션 ID·worktree를 적는다. 같은 세션인지는 이름이나 세션 ID로만 판단한다(pane 번호는 herdr 재시작 뒤 재사용됨). 지금 코드: `team.py:1520-1550`(기록), `team.py:2363` `same_agent`, `team.py:2391` `whoami`.

### 2.3 크기별 흐름: superpowers 방식

- 크기는 **세션이 판단해서 한 줄로 말하고 그대로 진행**한다. 사용자(또는 위임받은 orchestrator)가 뒤집을 수 있다. 띄울 때 지정하면 그걸 따른다. 작업 중에 커지면 멈추고 말한 뒤 한 단계 올린다.
- 흐름은 superpowers(obra/superpowers) brainstorming의 세 크기를 따른다.

| 크기 | superpowers의 이름 | 흐름 |
|---|---|---|
| small | 통째로 보여 준 변경 | 작업 → 인계 대기. 설계 문서·계획 없음 |
| normal | 작은 변경 | 짧은 설계 → (승인) → 작업 → 리뷰 → 인계 대기 |
| large | 프로젝트 | 설계 → 승인 → 계획 → 승인 → 작업 → 리뷰(반복) → 인계 대기 |

  - superpowers 원칙: 설계 승인 전에는 아무것도 만들지 않는다(HARD-GATE). 계획(writing-plans)은 설계 승인 뒤. 코드 리뷰는 큰 기능을 마친 뒤와 main merge 전에.
  - 인계는 superpowers finishing-a-development-branch: 테스트가 초록이어야 하고, 선택지는 ① 로컬 merge ② push + PR ③ 그대로 두기. 버리기는 사용자가 "discard"라고 쳤을 때만.
  - normal의 정확한 흐름(설계 승인을 받는지 등)은 superpowers 원문을 다시 읽고 확정한다 → 열린 질문 Q1.
- **harness는 가볍게.** superpowers처럼 스킬 문서 + 최소한의 hook. 단계를 코드로 강제하는 관문, 판정 위조 방지용 비밀 키 같은 건 만들지 않는다. 리뷰는 판정이 아니라 조언이다. 지적을 고칠지는 세션이 일차로 판단하고 애매하면 묻는다.
  - 참고로 omc(oh-my-claudecode)는 크기 분류 없이 사용자가 키워드/명령으로 모드를 고르고, Stop hook으로 멈추지 못하게 막는다. 무거운 쪽이라 따르지 않는다.

### 2.4 위임: orchestrator가 사람처럼 답한다

- 작업 세션은 사람에게 묻듯 묻는다: 설계 승인, 계획 승인, 작업 중 질문, API 오류로 멈춤, 인계 방식(커밋/PR/merge).
- 기본은 사용자가 답한다. **위임 스위치**를 켜면 orchestrator가 사람처럼 답한다. 스위치는 보드에 있고, 사용자가 orchestrator에게 말로 켜고 끌 수도 있다.
- 스위치는 **두 개**:
  - **인계 전**: 설계·계획 승인, 작업 중 질문, 오류 복구. 실수해도 로컬에만 남는다.
  - **인계 후**: 커밋/merge/push/PR. 밖으로 나가는 일이라 따로 켠다.
  - 단서(논의 중 동의): 인계 전 스위치가 켜져 있어도 worktree 밖을 건드리는 권한 요청, push, 외부 전송 같은 건 사람에게 올린다. 정확한 목록은 열린 질문 Q3.
- orchestrator는 감독자가 아니라 **사용자의 대리인**이다. 위임이 꺼져 있으면 세션의 물음에 끼어들지 않는다.

### 2.5 물음을 받고 답하는 방법: Claude Code 기본 기능

키 입력(`oke keys`)이나 화면 읽기(`oke read`)가 아니라 hook으로 받는다. 작업 세션에는 OKe 플러그인이 들어 있으니 hook이 그 안에서 돈다.

| 물음 | 방법 | 근거 |
|---|---|---|
| AskUserQuestion 팝업 | **PreToolUse hook**이 `permissionDecision: "allow"` + `updatedInput`(원래 `questions` 그대로 + `answers: {"질문 문장": "고른 답"}`)을 돌려주면 팝업 없이 진행한다. allow만으로는 부족하다. | https://code.claude.com/docs/en/hooks , https://code.claude.com/docs/en/tools-reference#askuserquestion-tool-behavior |
| 권한 대화상자 | **PermissionRequest hook**이 `decision: {behavior: "allow"\|"deny", ...}`를 돌려준다. deny에는 `message`, `interrupt`. | hooks 문서 |
| 평문 질문(턴을 끝내고 기다림) | 세션 사이 메시지(SendMessage) 또는 `herdr agent prompt`. 쉬는 세션에 보내면 턴이 시작된다. | 지금 팀 모드가 쓰는 방식 |
| orchestrator 깨우기 | 작업 세션의 **Stop hook**(턴이 끝날 때 즉시) + herdr 상태(`herdr agent get`의 `agent_status`: working/idle/done/blocked; API 오류·세션 죽음 대비). 사람이 herdr의 빨간불/초록불을 보고 반응하는 것과 같다. | `runtime_herdr.py:152` 근처 `agent wait --until ...` |

- 흐름: hook이 물음을 OKe 상태에 적고 orchestrator를 깨운다 → orchestrator가 `oke answer <작업> ...`(새 명령) → 기다리던 hook이 답을 받아 돌려준다. 시간 안에 답이 없으면 hook은 아무것도 하지 않고, 평소처럼 팝업이 떠서 사람에게 넘어간다. 위임이 꺼져 있으면 hook은 처음부터 통과.
- 주의:
  - 세션 사이 메시지는 권한 대화상자에 답할 수 없다("메시지는 사용자 동의로 치지 않는다"). 권한은 PermissionRequest hook으로만.
  - command hook 시간 제한은 기본 600초, hook마다 `"timeout"`으로 바꿀 수 있다. 시간 초과 시 기본은 막지 않음(`onFailure`). 상한은 문서에 없음.
  - Notification hook(`permission_prompt` 약 6초 뒤, `idle_prompt` 약 60초 뒤)은 사용자가 자리에 없어 보일 때만 오고 결정을 돌려줄 수 없다. 보조로만.
  - `askUserQuestionTimeout` 설정: 답 없는 질문이 닫히고 Claude가 스스로 판단해 진행한다. 위임 시 안전망 후보.
  - `--permission-prompt-tool`은 print 모드 전용, Channels는 research preview라 쓰지 않는다.

### 2.6 보드와 orchestrator

- 둘 다 같은 OKe 상태 위의 입구다. orchestrator는 필수 관문이 아니다.
- 보드: 세션마다 상태(일하는 중 / 나를 기다림 + 무엇을 묻는지 한 줄 / 끝남 + 결과 한 줄 / 멈춤), 위임 스위치 두 개, 한 마디 매크로("커밋해", "merge해", "리뷰 받아봐", "이 방향으로 다시")를 맞는 세션에 보내기, `oke attach`로 탭 이동.
- orchestrator: 말로 띄우기("이거 세 개로 나눠 띄워줘"), 여러 세션에 한 문장 지시, 상황 묻기, 위임받으면 답하기.
- 매크로를 보낸 뒤 OKe 코드는 결과만 싸게 확인한다(보고 안 된 파일이 커밋에 들어갔나, worktree가 깨끗한가, 테스트 종료 코드). 이상할 때만 알린다. 실행 자체는 맥락 가진 세션이 한다.
  - 알려진 한계(1.0): 매크로 뒤 확인은 worktree가 깨끗한지만 본다. 보고 안 된 파일이 커밋에 들어갔는지와 테스트 종료 코드는 보지 않는다.
  - 알려진 한계(1.0): "이 방향으로 다시"는 보드 버튼이 아니다. 자유 문장이 필요하므로 orchestrator에게 말하거나 세션 탭에 직접 친다.
  - 실제 drill에서 확인(2026-12-16): hook(asyncRewake)으로 들어간 매크로를 Claude Code가 자동 이벤트로 표시해, "내가 말할 때까지 커밋하지 마"라는 요청을 받은 세션이 "Commit this."를 따르지 않았다. 그래서 사용자 말(보드 매크로, 사용자가 보낸 `oke send`)은 herdr 안에서 세션 pane에 직접 입력해 보낸다. herdr 밖(백그라운드 세션)은 입력할 pane이 없어 hook 메시지로 남고, README가 `claude attach`로 직접 말하라고 안내한다. orchestrator가 쓴 말은 늘 hook 메시지다.

### 2.7 지금 코드에서

- 남길 것: herdr 연동(`runtime_herdr.py`: 탭/space/worktree 열기, `agent start/prompt/wait/get/read/send-keys`), 배치 규칙, 세션 식별(`same_agent`, `whoami`), 보드, 감시(멈춤 감지 → 알림), `oke attach`.
- 뺄 것: PM 계층, assignment/report 파일 절차, 단계 관문, 판정 기록과 비밀 키, orchestrator 필수 경유, 메모리 전부(→ claudentity).
- 새로 만들 것: 작업 세션 띄우기(크기·스위치 포함), 크기별 흐름 스킬, 물음 hook(PreToolUse/PermissionRequest/Stop) + `oke answer`, 위임 스위치 두 개, 매크로 전송 + 결과 확인.
- 최근 커밋 `fc34076`(worker/reviewer별 model·effort)은 지금 팀 모드 전용이다. 새 구조에서는 작업 세션 하나가 모델을 정하므로 대체로 사라진다. 세션의 model/effort를 띄울 때 정하는 설정으로 살릴지는 Q6.
  - **정함(2026-12-16): 살리지 않는다.** OKe는 작업 세션의 model과 effort를 정하지 않는다. 띄울 때 `--model`이나 `--effort`를 붙이지 않고, 크기별 기본값도 두지 않는다. 세션은 사용자의 Claude Code 설정을 따르고, 바꾸고 싶으면 사람이 그 세션에서 `/model`을 친다. 크기는 세션이 코드를 읽은 뒤에야 정해지므로 띄울 때 고른 모델이 맞는다는 보장이 없고, 그것을 맞추는 장치는 이득에 비해 무겁다. `fc34076`의 role별 설정은 팀 모드와 함께 지운다.

## 3. 열린 질문 (다음 세션에서 사용자와 정할 것)

1. **normal 흐름의 세부**: superpowers 원문(obra/superpowers의 brainstorming, writing-plans, requesting-code-review, finishing-a-development-branch)을 다시 읽고 small/normal/large 각각에서 어떤 승인과 리뷰가 있는지 확정. 사용자 지시는 "superpowers대로, small·normal·large 모두".
   - **정함(2026-12-16): 원문 그대로, OKe식 변형 없음.** 2.3의 표는 원문보다 가벼웠으므로 원문이 우선한다. 원문 기준으로는 small도 보여 준 변경에 "해도 될까요?" 승인을 받고, normal도 짧은 설계 승인 뒤 writing-plans → 계획 검토·실행 방식 선택 → 작업 → 브랜치 전체 리뷰를 거친다. large는 여기에 긴 설계 문서와 builder check가 붙는다. merge 전 리뷰는 크기와 상관없이 필수이고, 커밋된 적 없는 파일은 사용자가 답할 때까지 남긴다. 요청에 필요한 게 다 있으면 바로 하는 단계도 원문대로 둔다.
2. **harness 구체안**: 크기별 흐름을 무엇으로 지키게 할지. 후보: 띄울 때 첫 지시에 흐름 스킬을 넣기 / SessionStart hook으로 주입(superpowers 방식) / superpowers 플러그인 자체에 기대기(독립성 원칙과 충돌하는지).
   - **정함(2026-12-16): superpowers 플러그인에 기댄다(A).** 띄울 때 OKe는 superpowers 설치를 확인하고, 없으면 설치 안내와 함께 멈춘다. 흐름은 superpowers 자체 SessionStart hook(`using-superpowers`)과 스킬 체인이 맡는다. OKe의 첫 지시에는 OKe 쪽 사정만 넣는다: 크기를 지정했다면 그 크기, worktree는 이미 만들어져 있다는 것, 물음은 사람에게 하듯 하면 된다는 것. 스킬을 복사(B)하면 원문과 갈라지고, 요약(C)은 원문 그대로가 아니다. 독립성 원칙은 claudentity에 대한 것이므로 이것과 부딪히지 않는다.
   - 결과: 원문의 승인과 인계는 대부분 턴을 끝내고 기다리는 평문 질문이다. 그래서 위임 경로는 Stop hook이 주력이고 PreToolUse(AskUserQuestion)는 보조다.
3. **위임 스위치의 경계**: 인계 전 스위치에서도 사람에게 올릴 것의 목록. 스위치는 작업별인지 전역인지.
   - **정함(2026-12-16):**
     - 인계 전 스위치: 접근법 고르기, 설계 승인, 계획 승인·실행 방식, 작업 중 질문, 오류로 멈춤, spike 제안, base 브랜치 확인, worktree 안에서 끝나는 권한 요청(파일 수정, 읽기, 테스트 실행).
     - 인계 후 스위치: 인계 방식 세 가지(로컬 merge / push+PR / 그대로 두기).
     - 스위치와 상관없이 늘 사람에게 올림: worktree 밖을 건드리는 권한 요청(다른 폴더 쓰기, 전역 설치, 설정 파일), 인계가 아닌 외부 전송(웹으로 보내기, 이슈나 댓글, 배포), 되돌릴 수 없는 일(discard, 커밋된 적 없는 파일 지우기, `reset --hard`나 강제 push).
     - 애매한 Bash 명령은 orchestrator가 worktree 안에서 끝나는지 판단하고, 확신이 서지 않으면 사람에게 올린다.
     - 스위치는 작업별로 두고 기본값은 전역 설정에서 가져온다. 새 세션은 전역 기본값으로 시작하고, 띄운 뒤에는 보드나 말로 세션마다 바꾼다. "다 켜"는 모든 세션에 한꺼번에 적용한다.
4. **orchestrator가 답할 근거**: 사람처럼 답하려면 무엇을 보고 판단하나(세션의 설계/계획 문서, 사용자의 원래 요청, 이전 결정). 모르면 사용자에게 올리는 기준.
   - **정함(2026-12-16):**
     - 근거: ① 사용자의 원래 요청(띄울 때 받은 말을 상태 파일에 그대로 남김) ② 그 세션의 설계·계획 문서와 지금 묻는 메시지(세션이 추천한 답 포함) ③ 이전 결정(사용자가 직접 한 답, orchestrator가 대신 한 답) ④ 저장소 규칙(CLAUDE.md 등).
     - 대신 답할 때마다 상태 파일에 한 줄씩 남기고 보드에 보여 준다(무엇에 답했는지, 근거는 무엇인지). 판정을 기록하려는 게 아니라 사용자가 훑어보고 뒤집을 수 있게 하려는 것이다.
     - **인계 전 스위치는 on/off가 아니라 3단계로 둔다**(Q3의 "인계 전 스위치"를 대체). 사용자가 단계를 정한다.
       - 1단계: orchestrator가 끼어들지 않는다. 물음은 모두 사람이 받는다.
       - 2단계: orchestrator가 답한다. 단 brainstorming처럼 정답이 없는 물음(의도, 누구를 위한 것인지, 왜, 무엇이 성공인지)은 orchestrator가 판단해서 사용자에게 올린다.
       - 3단계: 완전 자율. 기록에 답이 없으면 세션이 추천한 답을 고르고, 보드에 "추정"으로 표시하고 알림을 한 번 띄운다. 세션은 멈추지 않는다.
     - 인계 후 스위치는 on/off 그대로 둔다. Q3의 "늘 사람에게 올림" 목록은 단계와 상관없이 적용한다.
     - 사용자가 추정한 답(또는 대신 한 답)을 뒤집으면, orchestrator가 그 세션에 "이 전제가 바뀌었다"고 보낸다. 무엇을 되돌릴지는 세션이 superpowers 흐름대로 판단한다.
5. **hook 시제품으로 확인할 것**: 여러 질문·복수 선택 팝업의 `answers` 형식(문서에 없음), OKe mod의 `tool.call`로 `updatedInput`을 돌려줄 수 있는지(아니면 command hook), hook이 오래 기다릴 때 세션 화면이 어떻게 보이는지, PermissionRequest가 AskUserQuestion에도 오는지.
   - **정함(2026-12-16): 구현 계획의 첫 작업을 시제품(spike)으로 하고 위 항목을 확인한다.** 아래 깨우기 경로 확인도 같은 시제품에 넣는다.
   - **다른 세션을 깨우는 경로(문서 확인, 2026-12-16):** 다른 세션 A의 hook이 이미 떠 있는 세션 B에 턴을 넣는 문서화된 방법은 없다. 이 때문에 2.5의 "Stop hook + `herdr agent prompt`로 orchestrator 깨우기"를 아래처럼 바꾸는 쪽으로 검토한다. 아래 방식은 herdr 없이도 동작한다.
     - `asyncRewake` command hook(https://code.claude.com/docs/en/hooks): 세션 자신의 hook이 백그라운드로 돌다가 exit 2로 끝나면 쉬고 있는 세션도 즉시 깨어난다. stderr가 system reminder로 Claude에게 보인다. 깨우는 쪽이 아니라 **깨어날 쪽이 직접 거는 방식**이다. 안: OKe 세션(orchestrator, 작업 세션)마다 턴이 끝날 때 자기 OKe 수신함을 지켜보는 watcher를 걸어 둔다. 확인할 것: 이 필드를 받는 이벤트, 쉬는 세션이 실제로 깨어나는지, system reminder로 온 매크로("커밋해")를 Claude가 사용자 지시로 받아들이는지.
     - 메시지 소켓(https://code.claude.com/docs/en/cross-session-messaging): hook에 `CLAUDE_CODE_MESSAGING_SOCKET`과 `_TOKEN`이 주어지고, 문서상 용도는 "자기 세션 소켓에 글 올리기"다. 다른 세션의 토큰으로 올리는 것은 문서에 없다. 대안으로만 둔다.
     - SendMessage: Claude만 호출할 수 있다. orchestrator → 작업 세션 방향에는 이것을 쓴다.
     - Monitor는 쉬는 세션을 깨운다는 문서가 없고 최대 30분 제한이 있다. `claude --resume <이름> "prompt"`는 실제 터미널에서만 동작하고 입출력을 가로채면 아무것도 보내지 않는다. Channels는 research preview라 쓰지 않는다.
6. **기존 코드 정리 범위와 순서**: 지금 팀 모드와 메모리 코드를 한 번에 지울지, 새 기능을 옆에 만들고 나서 지울지. README와 marketplace 설명(지금은 메모리 제품 설명)을 언제 바꿀지. 기존 설치 사용자 안내.
   - **정함(2026-12-16):** 작업은 브랜치 하나에서 하고, main은 merge 전까지 그대로 둔다. 순서는 아래와 같다.
     1. 메모리 코드를 지운다(2.1 목록 전부: 코드, 명령, hook, 테스트).
     2. 새 기능을 팀 모드 옆에 만든다(`runtime_herdr.py`, `same_agent`/`whoami`, 보드를 다시 씀).
     3. 새 흐름이 drill을 통과하면 팀 모드를 지운다(PM, assignment/report, 단계 관문, 판정 기록과 비밀 키, worker/reviewer/researcher agent).
     4. merge할 때 README(영·한), marketplace와 plugin.json 설명, 버전(→ 1.0.0)을 한 번에 바꾼다.
   - 기존 설치 사용자는 본인 한 명뿐이다. 옮겨 주는 장치나 안내는 만들지 않는다.
   - **잔재 0이 요구 사항이다.** 계획의 마지막 작업으로 잔재 점검을 따로 둔다. 확인할 곳: 지운 개념의 이름(PM, assignment, report, verdict, 관문, basic, learn, wiki, recall, embed, prov, hire 등)이 코드, 테스트, 스킬, 명령, agent, hook 설정, `types/`, README, drill/bench, docs에서 grep으로 나오지 않을 것. 쓰지 않는 함수, 상태 파일 필드, 설정 키, 테스트 fixture도 남기지 않는다. 사용자 홈의 옛 데이터(`~/.oke`의 메모리 등)는 지우지 않고 목록만 보고한다.
7. **orchestrator 세션**: 사용자가 연 일반 세션인지 OKe가 띄우는지. claudentity가 함께 있으면 어떤 identity가 붙는지는 claudentity 쪽 일이고 OKe는 관여하지 않는다(독립성).
   - **정함(2026-12-16): 사용자가 연 일반 세션이 orchestrator가 된다.** 아무 세션에서 `/oke:orchestrate`를 치면 그 세션이 orchestrator로 등록된다(`whoami`로 세션 ID를 적음). orchestrator는 한 번에 하나만 두고, 다른 세션에서 치면 그쪽으로 넘어간다. 위임 물음이 오면 사용자와 대화하던 그 세션에 턴으로 들어온다. 등록된 orchestrator가 없거나 죽어 있으면 위임 물음은 시간이 지난 뒤 평소처럼 사람에게 가고, 보드에 그 상태를 표시한다.
   - **정함(2026-12-16): herdr는 필수가 아니다.** orchestrator가 herdr 안에 있으면 작업 세션을 2.2 규칙대로 herdr space에 띄운다. herdr 밖에 있으면 백그라운드 세션(`claude --bg --name <작업>`, 지금의 `runtime_bg.py`)으로 띄운다. 이때 사용자는 `claude agents`로 세션 목록을 보고 `claude attach <이름>`으로 들어간다. 새 터미널 창은 열지 않는다(OS마다 방법이 달라서). 세션 깨우기는 Q5의 수신함과 `asyncRewake` 방식으로 하며, 둘 다 herdr와 상관없다.

## 4. 참고

이전 세션의 보고서(로컬, 커밋 안 됨: `docs/reports/`). 버린 안도 섞여 있으니 결정 근거로만 본다.

- `2026-12-15-turns-models-agents.html`: 턴 수 베이스라인(응답 75, 메시지 8, 팝업 3)과 측정 방법.
- `2026-12-15-turn-flow-and-daemon.html`: 지금 흐름의 시퀀스 다이어그램, 데몬 검토(만들지 않기로).
- `2026-12-15-option-c-engine.html`: 엔진 안(채택 안 함).
- `2026-12-15-team-mode-redesign-ux.html`: 백지 설계의 사용자 경험(보드 모형, 장면, 자율 다이얼). 이 문서의 2.2, 2.6이 여기서 나왔다. 단 거기의 "자율 다이얼(손으로/반자동/끝까지)"은 이 문서의 크기별 흐름 + 위임 스위치 두 개로 대체됐다.
