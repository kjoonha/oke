<p align="center">
  <img src="docs/assets/logo.svg" alt="OKe" width="120">
</p>

<h1 align="center">OKe</h1>

<p align="center">
  <b>Claude Code 세션 여러 개를 한 번에.<br>그중 하나가 나 대신 나머지에 답한다.</b>
</p>

<p align="center">
  <a href="https://github.com/kjoonha/oke/actions/workflows/ci.yml"><img src="https://github.com/kjoonha/oke/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <img src="https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fraw.githubusercontent.com%2Fkjoonha%2Foke%2Fmain%2Foke%2F.claude-plugin%2Fplugin.json&query=%24.version&label=version&color=7a4fd1" alt="version">
  <a href="https://github.com/kjoonha/oke/stargazers"><img src="https://img.shields.io/github/stars/kjoonha/oke?style=flat&logo=github" alt="GitHub stars"></a>
  <img src="https://img.shields.io/badge/Claude%20Code-plugin-d97757" alt="Claude Code plugin">
  <img src="https://img.shields.io/badge/platform-Linux%20%7C%20macOS%20%7C%20Windows-555" alt="Linux | macOS | Windows">
</p>

<p align="center">
  <a href="README.md">English</a> | <b>한국어</b>
</p>

<p align="center">
  <img src="docs/assets/hero.svg" alt="OKe orchestrator가 세션 셋을 띄우고, 한 세션의 물음에 나처럼 답한다" width="100%">
</p>

Claude Code 세션 다섯 개를 나란히 돌리면 빠를 것 같다. 하루가 탭 사이를 오가며 *"승인"*, *"응, 커밋해"*, *"A로 가"*를 치는 일로 바뀌기 전까지는. **OKe가 그 오가는 일을 대신한다.**

## ✨ 무엇을 주나

- 🌿 **작업 하나에 세션 하나, worktree 하나.** *"로그인 버그 고치고, 따로 CSV 내보내기도 붙여"*라고 하면 세션 둘이 각자 브랜치에서 시작한다.
- 🧭 **나처럼 답하는 대리인.** 세션이 멈춰 물으면 orchestrator가 물음을 읽고 내가 답했을 대로 답한다. 어느 세션에 답해도 되는지는 내가 정한다.
- 🔒 **위험한 결정은 늘 내 몫.** 되돌릴 수 없거나 위험한 일은 나에게 가져오라고 orchestrator에게 지침으로 정해 두었다. force push, worktree 밖에서 지우는 일, 컴퓨터 전체에 설치하는 일이 그렇다. 나머지는 나처럼 판단한다. 내가 부탁한 일은 진행하고, 부탁하지 않은 일은 나에게 가져온다. orchestrator가 답하는 것은 Claude Code가 묻는 것뿐이다. auto 모드의 Claude Code는 [아무에게도 묻지 않고](docs/guide.md#what-is-always-yours) 명령을 실행할 수 있다.
- 👀 **한눈에.** 보드에 모든 세션이 보이고, 세션마다 작은 밴드가 지금 누가 답하는지 알려준다.

작업 세션은 평범한 Claude Code 세션이다. 언제든 열어서 직접 말할 수 있고, 내 말이 먼저다.

## 🚀 바로 시작

설치:

```
claude plugin install superpowers@claude-plugins-official
claude plugin marketplace add kjoonha/oke
claude plugin install oke@oke
```

<sub>Claude Code 2.1.348 이상, Python 3.8 이상, git이 필요하다. [herdr](https://herdr.dev)나 [herdr-app](https://github.com/herdrdev/herdr-app)은 선택이다. 있으면 세션마다 탭이 생기고, 없으면 세션은 백그라운드에서 돈다.</sub>

무언가 안 되면 `/oke:doctor`를 입력한다. 설정을 점검하고 고치는 법을 알려 준다.

그다음은 명령 세 개면 된다:

### 1. `/oke:orchestrate`: 일 맡기기

아무 Claude Code 세션에서 입력하면 그 세션이 orchestrator가 된다. 그리고 원하는 것을 내 말로 말한다.

```
로그인 타임아웃 버그 고쳐 줘. 그리고 다른 세션에서 리포트 페이지에 CSV 내보내기를 붙여 줘.
```

<p align="center">
  <img src="docs/assets/qs-orchestrate.svg" alt="요청이 orchestrator로 가고, orchestrator가 작업마다 세션 하나를 각자 브랜치에서 띄운다" width="100%">
</p>

작업마다 Claude Code 세션 하나와 worktree 하나가 생긴다. 새 브랜치 `oke/<이름>` 위에서. OKe는 내가 말한 대로만 일을 나눈다.

### 2. `/oke:board`: 한눈에 보고, 누가 답할지 고르기

<p align="center">
  <img src="docs/assets/qs-board.svg" alt="보드: 세션을 나를 기다림, orchestrator 차례, 일하는 중으로 묶어 한 줄씩" width="100%">
</p>

세션을 "지금 누구 차례인가"로 묶는다. **나를 기다리는 세션**이 맨 위, 그다음 orchestrator가 답하는 중인 세션, 일하는 중인 세션. 세션마다 한 줄이고, 펼치면 메시지 전체가 보인다.

스위치 두 개가 orchestrator가 그 세션에 무엇을 대신할지 정한다. **auto-answer**를 켜면 접근 방식과 계획부터 중간에 생긴 물음까지, 내가 했을 대로 답한다. **auto-ship**을 켜면 마무리까지 맡는다. merge, 또는 push하고 PR 열기. 둘 다 꺼진 채로 시작한다. 첫 세션이 뜨면 orchestrator가 대신 답해도 될지 한 번 묻는다. **go**를 누르면 그 세션으로 바로 간다. 보드 색은 `~/.oke/config.json`의 `"theme"`으로 고른다.

### 3. `/oke:adopt`: 이미 시작한 세션 넘기기

<p align="center">
  <img src="docs/assets/qs-adopt.svg" alt="돌고 있는 세션에서 /oke:adopt login-fix로 넘기면, 프롬프트 위 밴드가 orchestrator가 지켜본다고 알려 준다" width="100%">
</p>

내가 직접 연 세션에서 일하던 중인가? 그 세션에서 `/oke:adopt <이름> [orchestrator에게 남길 말]`을 입력한다. 세션은 그 자리 그대로다. 다시 시작하지도, 새 worktree를 만들지도 않는다. 다른 세션처럼 보드 줄과 밴드가 생기고, orchestrator는 내가 거기서 지금까지 입력한 말을 읽는다.

## 🐈 밴드 마스코트 고르기

<p align="center">
  <img src="docs/assets/mascots.svg" alt="밴드 마스코트 23종" width="100%">
</p>

`~/.oke/config.json`에 `"band_mascot": "rocket"`처럼 넣는다. 세션이 일하는 동안 더 빨리 움직인다.

## ⚙️ 설정

설정은 `~/.oke/config.json` 한 파일에 적는다. 파일이 없으면 만들고, 바꿀 것만 넣으면 된다. 나머지는 기본값으로 동작한다.

```json
{
  "band_mascot": "rocket",
  "theme": "light",
  "diff_tool": "git gui"
}
```

| 키 | 기본값 | 정하는 것 |
|---|---|---|
| `ask_wait_seconds` | `300` | 팝업을 내게 보여 주기 전에 orchestrator의 답을 기다리는 시간(초, 최대 300) |
| `permission_mode` | `null` | 작업 세션이 시작하는 권한 모드. `null`이면 내 Claude Code 설정 |
| `band_size` | `"medium"` | 밴드 크기: `small`, `medium`, `large`, `off` |
| `band_mascot` | `"cat"` | 밴드 마스코트 |
| `theme` | `"default"` | 보드와 밴드의 색: `default`, `claude`, `mascot`, `plain`, `light` |
| `diff_tool` | `"board"` | **diff**를 여는 곳: `board`, `gitk`, `git gui`, 또는 내 명령 |

자세한 설명은 [가이드(영어)의 설정](docs/guide.md#configuration)에 있다. 잘못 적은 설정은 세션을 시작할 때 알려 준다.

## 📖 더 보기

| | |
|---|---|
| [세션 띄우기](docs/guide.md#starting-sessions) | 세션이 어디서 도는지, worktree, 닫기 |
| [돌고 있는 세션 넘기기](docs/guide.md#handing-over-a-running-session) | `/oke:adopt` |
| [스위치](docs/guide.md#switches-who-answers-a-session) | orchestrator가 답해도 되는 것, 늘 내 몫인 것 |
| [보드](docs/guide.md#the-board) · [밴드](docs/guide.md#the-band) | 한눈에 보기 |
| [설정](docs/guide.md#configuration) · [개인정보와 비용](docs/guide.md#privacy-and-cost) | 나머지 |

OKe는 내 컴퓨터에서 돈다. 서버도 데몬도 없다. 세션마다 내 Claude 계정으로 평소처럼 과금되니, 세션이 많을수록 비용도 늘어난다.
