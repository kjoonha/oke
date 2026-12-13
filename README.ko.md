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
  <img src="docs/oke-band.svg" alt="OKe 캐릭터들이 일하는 모습: disco, slime, mushroom theme 의 orchestrator, PM, worker, reviewer">
</p>

<p align="center">
  <b>쓸수록 그 일을 더 잘 아는 Claude.</b>
</p>

## 무엇을 하나

Claude 에게 한 번 말하면, 다음 세션들이 그걸 안다.

```
월요일   "테스트 전에 `docker compose up db` 를 먼저 띄워야 해."
목요일   Claude 가 테스트 전에 알아서 DB 를 띄운다.
```

OKe 는 배운 것을 **PM** 별로 보관한다. PM 은 `backend`, `docs` 같은 이름 붙은 역할이다. 그 PM 으로 일하는 세션은 어느 폴더에서든 PM 이 아는 것을 안고 시작한다.

## 설치

```
claude plugin marketplace add kjoonha/oke
claude plugin install oke@oke
```

Claude Code 2.1.322 이상, Python 3.8 이상, git 이 필요하다.

## 쓰는 법

따로 실행할 것은 없다. 평소처럼 일하면 된다.

- **알아서 배운다.** 세션이 끝나면 다음 세션이 알아야 할 것을 남긴다: 명령, 규칙, 함정, 당신이 고쳐 준 것.
- **세션마다 PM 을 고른다.** 요청을 보고 맞는 PM 을 고르고, 어느 PM 인지 한 줄로 알려 준다.
- **배운 것이 보인다.** 프롬프트 위 한 줄에 뜬다: `✦ backend · learned 3 today`.

## 다루는 법

| 하고 싶은 것 | 방법 |
|---|---|
| OKe 가 아는 것 보기 | `/oke:memory`, 또는 프롬프트 위 줄 클릭 |
| 틀린 내용 지우기 | `/oke:memory forget <내용>`, 또는 옆의 ✕ |
| 마지막 학습 되돌리기 | `/oke:memory undo` |
| 이 폴더는 읽지 않기 | `/oke:memory exclude` |
| 잠시 학습 멈추기 | `/oke:memory pause`, 다시 켤 때 `resume` |
| PM 직접 만들기 | `/oke:hire <역할>` |
| OKe 가 아는 것과 지난 세션이 한 일 찾기 | `/oke:memory search <단어>` |
| PM 의 모든 세션이 따를 규칙 정하기 | `/oke:memory pin <규칙>` (보기: `/oke:memory rules`) |
| 저장소의 커밋 메시지로 PM 시작하기 | `oke pm import --from-git <repo>` |
| PM 을 Codex, Cursor 같은 다른 에이전트에 주기 | `oke pm export <pm> --agents-md -o AGENTS.md` |

## 개인정보와 비용

- OKe 가 보관하는 것은 모두 내 컴퓨터의 `~/.oke` 에 있는 평범한 markdown 이다.
- 학습은 내 Claude 계정으로 돌린다. 세션당 2센트 정도이고, 하루 $2 를 넘으면 그날은 멈춘다.
- 비밀번호, 토큰, 키는 저장하지 않고, 학습 모델에 넘기기 전에 지운다. 그 밖에 읽히고 싶지 않은 것은 `<private>...</private>` 로 감싸면 OKe 가 읽지 않는다.

## 효과가 있나?

함정이 하나씩 숨은 프로젝트 다섯 개에서 (예: 환경 변수가 있어야 도는 테스트), 기억이 있는 세션 15번과 없는 세션 15번을 돌렸다:

| | OKe 없이 | OKe 와 함께 |
|---|---|---|
| 통과한 과제 | 11 / 15 | 15 / 15 |
| 함정에 빠진 횟수 | 7 | 0 |
| 평균 턴 수 | 8.2 | 6.9 |

자세히: [bench/memory/RESULTS.md](bench/memory/RESULTS.md).

## 더 보기

- [작동 방식, 모든 설정, 오프라인 설치](docs/basic-mode.ko.md)
- [Team mode (실험 기능)](docs/team-mode.md): 여러 job 이 동시에 진행된다. job 마다 자기 PM session 이 있고, worker 와 reviewer 는 그 PM 의 subagent 다
- `/oke:automate`: 정해진 시간에 프롬프트 실행
