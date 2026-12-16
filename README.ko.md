<h1 align="center">OKe</h1>

<p align="center">
  <a href="README.md">English</a> | <b>한국어</b>
</p>

<p align="center">
  <a href="https://github.com/kjoonha/oke/actions/workflows/ci.yml"><img src="https://github.com/kjoonha/oke/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <img src="https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fraw.githubusercontent.com%2Fkjoonha%2Foke%2Fmain%2Foke%2F.claude-plugin%2Fplugin.json&query=%24.version&label=version&color=7a4fd1" alt="version">
  <a href="https://github.com/kjoonha/oke/stargazers"><img src="https://img.shields.io/github/stars/kjoonha/oke?style=flat&logo=github" alt="GitHub stars"></a>
  <img src="https://img.shields.io/badge/Claude%20Code-plugin-d97757" alt="Claude Code plugin">
  <img src="https://img.shields.io/badge/platform-Linux%20%7C%20macOS%20%7C%20Windows-555" alt="Linux | macOS | Windows">
</p>

<p align="center">
  <b>Claude Code 세션 여러 개를 손으로 다루던 그대로.</b>
</p>

## 무엇을 하나

이렇게 일하고 있을지도 모른다. Claude Code 세션 몇 개를 나란히 띄운다. 작업마다 하나, 각자 자기 worktree에서. 세션 사이를 오가며 말한다. "커밋해", "merge해", "리뷰 받아봐", "이 방향으로 다시 해봐". 세션이 많아지면 이렇게 오가는 것이 일이 된다.

OKe가 그 오가는 일을 대신한다.

- 작업마다 **Claude Code 세션 하나와 git worktree 하나**를 만들고, 요청을 넣는다.
- 세션은 자기 맥락으로 일을 끝까지 한다. 설계, 코드, 테스트, 리뷰, 커밋, merge까지. 흐름은 [superpowers](https://github.com/obra/superpowers)를 그대로 따른다.
- 세션이 물으면 내가 답한다. 또는 **orchestrator**가 대신 답한다. **내가 허락한 만큼만.**
- **보드**에서 모든 세션을 한눈에 본다. 매크로는 버튼 하나다.

작업 세션은 평범한 Claude Code 세션이다. 언제든 열어서 직접 말할 수 있다.

## 설치

필요한 것:

- Claude Code
- Python 3.8 이상
- git
- [superpowers](https://github.com/obra/superpowers) 플러그인. 작업 세션이 이 흐름을 따른다. 없으면 `oke start`가 설치 안내와 함께 멈춘다.
  ```
  claude plugin install superpowers@claude-plugins-official
  ```
- [herdr](https://herdr.dev) (선택). 없으면 세션이 백그라운드로 뜬다.

그다음 OKe를 설치한다.

```
claude plugin marketplace add kjoonha/oke
claude plugin install oke@oke
```

OKe는 모델과 effort를 정하지 않는다. 작업 세션은 내 Claude Code 설정을 그대로 쓴다. 바꾸고 싶으면 그 세션에서 `/model`을 친다.

### 0.9에서 올리는 경우

OKe 1.0은 한 가지만 한다. 작업 세션을 돌린다. 팀 모드는 없어졌다. 메모리 기능(`/oke:memory`, `/oke:hire`, PM, 학습)도 없어졌다. `~/.oke`의 옛 데이터는 그대로 둔다. OKe 1.0은 그것을 읽지 않는다. 필요 없으면 직접 지우면 된다.

## 세션 띄우기

아무 Claude Code 세션에서 `/oke:orchestrate`를 친다. 그 세션이 orchestrator가 된다. 그다음 하고 싶은 일을 평소 말로 한다.

```
로그인 타임아웃 버그 고쳐 줘. 그리고 다른 세션에서 리포트 페이지에 CSV 내보내기 넣어 줘.
```

작업마다 세션 하나를 띄우고, 작업 이름을 붙인다. 나누는 것은 내가 말한 대로만 한다. 각 세션은 이것을 받는다.

- **자기 worktree**. 새 브랜치 `oke/<이름>`. 폴더가 git 저장소 안에 있을 때다(git 밖의 폴더는 그 자리에서 쓴다).
- 내 요청을 그대로 첫 프롬프트로.

세션이 뜨는 곳:

| orchestrator가 있는 곳 | 작업 세션이 뜨는 곳 |
|---|---|
| herdr 안 | 새 herdr 탭(포커스는 옮기지 않음). worktree의 space에 뜬다. worktree는 `~/.herdr/worktrees/<저장소>/` 아래에 생긴다. |
| herdr 밖 | 백그라운드 세션(`claude --bg`). `claude agents`로 목록을 보고, `claude attach <이름>`으로 들어간다. worktree는 `<저장소>/.claude/worktrees/` 아래에 생긴다. |

일이 끝나면 orchestrator에게 닫아 달라고 한다(탭이나 백그라운드 세션). 또는 정리해 달라고 한다(worktree, merge된 브랜치, 기록). 정리는 커밋된 적 없는 파일을 지우지 않는다. 거절하고 그 목록을 보여 준다. 남은 것이 git이 무시하는 파일뿐이면(`__pycache__/`, `node_modules/`, `.claude/settings.local.json`) 내가 직접 `oke clean <이름> --discard-ignored`를 실행할 수 있다. orchestrator는 이것을 쓰지 않는다.

## 크기와 superpowers 흐름

세션은 코드를 읽고 작업 크기를 정한다. 한 줄로 말하고 그대로 진행한다. 다르게 말하면 그걸 따른다. 띄울 때 크기를 정해 줄 수도 있다. 하다가 커지면 멈추고 말한 뒤 한 단계 올린다.

흐름은 superpowers 원문 그대로다. OKe가 바꾼 것은 없다.

| 크기 | 흐름 |
|---|---|
| small | 변경을 보여 주고 "해도 될까요?" → 작업 → 인계 |
| normal | 짧은 설계 → 승인 → 계획 → 작업 → 브랜치 전체 리뷰 → 인계 |
| large | 설계 문서 → 승인 → 계획 → 승인 → 작업 → 리뷰 → 인계 |

인계할 때는 테스트가 통과해야 한다. 셋 중 하나를 고른다. 로컬 merge, push하고 PR, 그대로 두기. "discard"라고 말하지 않으면 아무것도 버리지 않는다.

## 위임: 세션의 물음에 누가 답하나

세션은 사람에게 묻듯 묻는다. 이 설계 괜찮나, 어느 방법으로 할까, API가 실패했다, 인계는 어떻게 할까. 세션마다 스위치가 두 개 있다.

**단계, 인계 전** (1, 2, 3):

| 단계 | 누가 답하나 |
|---|---|
| 1 | 내가 답한다. orchestrator는 끼어들지 않는다. (기본값) |
| 2 | orchestrator가 답한다. 단 정답이 없는 물음(무엇을 위한 건지, 누구를 위한 건지, 무엇이 성공인지)은 나에게 온다. |
| 3 | orchestrator가 늘 답한다. 기록에 답이 없으면 세션이 추천한 답을 고르고, 보드에 **추정**으로 표시한다. |

**인계, 일이 끝난 뒤** (on, off. 기본값 off): orchestrator가 merge, PR, 그대로 두기까지 고를지. off면 내가 고른다.

새 세션은 기본값으로 시작한다. 세션마다 언제든 바꿀 수 있다. 보드에서, 또는 orchestrator에게 말로("login-fix는 3단계로", "전부 인계 켜").

orchestrator는 이것을 보고 답한다. 내 원래 요청, 그 세션의 설계와 계획, 이전 결정, 저장소의 CLAUDE.md. 대신 답할 때마다 이유와 함께 `~/.oke/work/<이름>/log.jsonl`에 기록하고, 마지막 답은 보드의 그 세션 줄 아래에 보인다. 그래서 훑어보고 뒤집을 수 있다. 뒤집으면 orchestrator가 그 세션에 전제가 바뀌었다고 알린다.

**단계와 상관없이 늘 나에게 오는 것:**

- worktree 밖을 건드리는 권한 요청(다른 폴더, 전역 설치, 설정 파일)
- 인계가 아닌 외부 전송(웹, 이슈, 댓글, 배포)
- 되돌릴 수 없는 일(discard, 커밋된 적 없는 파일 지우기, `reset --hard`, 강제 push)

orchestrator가 팝업 물음이나 권한 요청을 나에게 올리면, 그 세션에 바로 뜬다. orchestrator가 없거나, 5분(`ask_wait_seconds`, 기본 300) 안에 답하지 않으면 물음은 평소처럼 나에게 온다.

## 보드

`/oke:board`를 치면 pane이 열린다. 작업 세션마다 한 줄이다.

- 상태: 런타임(herdr 또는 `claude agents`)이 알려 주는 그대로, 따로 판단하지 않는다: **working**(일하는 중), **blocked**(대화상자에서 멈춤), **idle**(쉼), **done**(끝남). **waiting**은 OKe가 orchestrator에게 물음이나 권한을 들고 있을 때뿐이다(무엇을 묻는지 한 줄). **stopped**(꺼짐), **unknown**(이번에는 OKe가 실행 중인 세션 목록을 얻지 못함). 쉬는 세션(idle, done)은 마지막 메시지의 마지막 줄을 그대로 보여 주고, 오류로 끝난 턴이면 그 오류를 보여 준다.
- 추정으로 답한 수, orchestrator의 마지막 답
- **L1 / L2 / L3**: 단계. 누르면 다음 단계로 간다.
- **handoff on / off**: 인계 스위치
- 매크로: **commit**("Commit this."), **merge**("Merge this."), **review**("Get a code review of this.")
- **go**: 그 세션으로 간다(herdr 탭, 또는 `claude attach` 줄을 보여 줌).

맨 위 줄은 orchestrator가 떠 있는지, 새 세션의 기본값이 무엇인지 보여 준다. 세션이 기다리기 시작하거나, 대화상자에서 멈추거나(blocked), 꺼지면 알림이 한 번 뜬다. 새 추정이 생겨도 한 번 뜬다.

매크로는 내 말을 세션에 넣는 것이다. 일은 세션이 자기 맥락으로 한다. 그 뒤 OKe는 worktree에 커밋 안 된 변경이 남았는지 본다. 남았으면 worktree가 깨끗해질 때까지 그 줄에 경고를 띄운다.

herdr 안에서는 매크로를 세션 pane에 직접 입력하고 보낸다. 내가 친 것과 같다. herdr 밖에서는 입력할 pane이 없으므로 매크로(그리고 `oke send`로 보낸 말)가 hook 메시지로 들어간다. Claude Code는 hook 메시지를 자동 이벤트로 표시하므로, 세션이 앞선 지시(예: "내가 말할 때까지 커밋하지 마")와 부딪히는 말은 따르지 않을 수 있다. 그럴 때는 `claude attach <이름>`으로 들어가서 직접 말한다.

## orchestrator

`/oke:orchestrate`를 친 세션이 orchestrator가 된다. 한 번에 하나다. 다른 세션에서 치면 그쪽으로 넘어간다. orchestrator는 감독자가 아니라 내 대리인이다. 위임이 꺼져 있으면 세션 일에 끼어들지 않는다.

사람에게 말하듯 말하면 된다.

- "이거 세 개로 나눠 띄워 줘."
- "전부 main에 rebase하라고 해."
- "다들 뭐 하고 있어?"
- "docs 세션은 2단계로 해."

작업 세션의 물음은 쪽지로 온다. orchestrator의 턴이 끝난 뒤 들어온다. 세션의 단계 안에서 답하고, 나머지는 나에게 한 줄로 올린다.

## 예약 실행

`/oke:automate`는 정해진 때에 프롬프트를 돌린다(매일 아침, 두 시간마다, 매주...). 무엇을, 어디서, 얼마나 자주 할지 묻는다. 그다음 crontab(Linux, macOS)이나 작업 스케줄러(Windows)에 등록한다. 그때가 되면 그 폴더에서 백그라운드 Claude Code 세션이 저장된 프롬프트로 시작한다.

## 개인정보와 비용

- OKe의 상태는 내 컴퓨터의 `~/.oke`에 있다. 세션 목록, 각 요청, 물음과 답, 대신 답한 기록. OKe 자신은 어디에도 아무것도 보내지 않는다.
- 서버나 데몬은 없다. Claude Code의 hook으로 동작한다.
- 작업 세션 하나하나가 온전한 Claude Code 세션이다. 내 계정으로 돌고, 평소처럼 요금이 든다. 세션이 많을수록 더 든다. orchestrator도 세션 하나다.
