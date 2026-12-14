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

<p align="center">
  <img src="docs/figures/basic-session.ko.svg" alt="PM shop 으로 일하는 Claude Code 세션: 프롬프트 위 띠에 PM 이 오늘 배운 것이 보인다" width="820">
</p>

## 설치

```
claude plugin marketplace add kjoonha/oke
claude plugin install oke@oke
```

Claude Code 2.1.322 이상, Python 3.8 이상, git 이 필요하다. 백그라운드에서 도는 것도, 따로 띄울 DB 나 서버도 없다.

## 기본 모드: 알아서 쌓이는 기억

따로 실행할 것은 없다. 평소처럼 일하면 된다.

- **알아서 배운다.** 세션이 끝나면 짧은 모델 호출 한 번이 다음 세션이 알아야 할 것을 남긴다: 명령, 규칙, 함정, 당신이 고쳐 준 것. 배울 것이 없는 세션이 대부분이고, 그때는 아무것도 쓰지 않는다.
- **세션마다 PM 을 고른다.** 요청을 보고 맞는 PM 을 고르고, 어느 PM 인지 한 줄로 알려 준다.
- **내 규칙은 늘 지킨다.** "main 에 바로 push 하지 마" 라고 하면, 그 PM 의 모든 세션이 배운 사실과 따로 보는 규칙이 된다. 규칙이 되는 것은 당신이 한 말뿐이다: 모델이 짐작한 규칙이나 남이 준 묶음의 규칙은 보통 사실로 남는다.
- **기억에는 상한이 없고, 시작은 예산 안에서.** PM 은 배운 사실을 모두 간직한다. 세션은 규칙과, 이 저장소에서 배운 사실을 먼저, 그다음 최신 것을 안고 시작하고, 나머지는 찾아 쓴다: 첫 프롬프트가 거기 맞는 줄을 불러오고, `/oke:memory search` 가 지난 세션의 일지까지 찾는다.
- **새 말이 이기고, 낡은 것은 표시된다.** 줄마다 언제 한 말인지, 어느 파일에 관한 것인지 기록한다. 먼저 한 말이 나중 말을 덮어쓰지 못하고, 그 뒤 파일이 바뀐 줄은 세션이 확인할 때까지 `[verify first]` 가 붙는다.
- **내 언어로 찾기 (선택).** 로컬 다국어 임베딩 모델이 한국어 질문으로 영어 wiki 줄을 찾는다. 없으면 단어로 찾는다. 명령 하나로 설치되고, 인터넷 없는 곳에도 들인다.
- **배운 것이 보인다.** 프롬프트 위 한 줄에 뜬다: `✦ backend · learned 3 today`.

## 다루는 법

| 하고 싶은 것 | 방법 |
|---|---|
| OKe 가 아는 것 보기 | `/oke:memory`, 또는 프롬프트 위 줄 클릭 |
| OKe 가 아는 것과 지난 세션이 한 일 찾기 | `/oke:memory search <단어>` |
| PM 의 모든 세션이 따를 규칙 정하기 | `/oke:memory pin <규칙>` (보기: `/oke:memory rules`) |
| 틀린 내용 지우기 | `/oke:memory forget <내용>`, 또는 옆의 ✕ |
| 어디서 배운 것인지 보기 | `/oke:memory why <내용>` |
| 마지막 학습 되돌리기 | `/oke:memory undo` |
| 이 폴더는 읽지 않기 | `/oke:memory exclude` |
| 잠시 학습 멈추기 | `/oke:memory pause`, 다시 켤 때 `resume` |
| PM 직접 만들기 | `/oke:hire <역할>` |
| 언어를 넘어 찾기 (선택) | `oke setup embeddings` ([인터넷 없는 곳도](docs/basic-mode.ko.md#내-언어로-찾기-선택-임베딩)) |
| 저장소의 커밋 메시지로 PM 시작하기 | `oke pm import --from-git <repo>` |
| PM 을 Codex, Cursor 같은 다른 에이전트에 주기 | `oke pm export <pm> --agents-md -o AGENTS.md` |

## 효과가 있나?

**함정.** 함정이 하나씩 숨은 프로젝트 다섯 개에서 (예: 환경 변수가 있어야 도는 테스트), 기억이 있는 세션 15번과 없는 세션 15번을 돌렸다:

| | OKe 없이 | OKe 와 함께 |
|---|---|---|
| 통과한 과제 | 11 / 15 | 15 / 15 |
| 함정에 빠진 횟수 | 7 | 0 |
| 평균 턴 수 | 8.2 | 6.9 |

**공개 벤치마크**, 배포되는 그대로의 OKe 로 (sonnet):

| 벤치마크 | 무엇을 묻나 | OKe |
|---|---|---|
| [MemoryCode](https://arxiv.org/abs/2502.13791) (ACL 2025), 대화 14개 | 여러 세션에 걸쳐 주어지고 바뀌는 멘토의 코딩 규칙 따르기 | 최신 규칙의 **0.99** 를 지킴 (기억 없이 0.00, 대화 전체를 붙여 넣으면 0.99) |
| [Hindsight](https://github.com/vectorize-io/hindsight) 의 메모리 평가 | 맞는 사실을 남기기, 나중 말이 먼저 말을 대체하기 | 22 중 19 보관, 교체 5 / 5, 코딩 세션 8 / 8 |
| LOCOMO, claude-mem 의 검색 평가 | 질문 1,535개마다 답이 되는 대화 턴 찾기 | recall@10 **0.65** (claude-mem 발표치 0.56) |

자세히: [bench/memory/RESULTS.md](bench/memory/RESULTS.md).

## OKe 와 claude-mem

둘 다 Claude Code 세션을 넘어 기억한다. 고른 길이 다르다:

| | OKe | [claude-mem](https://github.com/thedotmack/claude-mem) |
|---|---|---|
| 무엇을 남기나 | 짧은 사실, 당신의 규칙, 절차 page. 역할 (PM) 별로 | 세션의 도구 사용을 관찰한 기록과 세션 요약. 프로젝트별로 |
| 어떻게 배우나 | 세션 한 토막이 끝나면 모델 호출 한 번. 대부분은 아무것도 쓰지 않는다 | 일하는 동안 관찰 에이전트가 도구 사용을 기록으로 바꾼다 |
| 어디에 있나 | `~/.oke` 의 평범한 markdown: 읽고, 고치고, git 에 둘 수 있다 | `~/.claude-mem` 의 SQLite 와 Chroma 벡터 저장소 |
| 무엇이 도나 | 백그라운드 없음: Claude Code 의 hook 만 | 로컬 worker 서비스 (Bun) 와 웹 뷰어 |
| 필요한 것 | Python 3.8+, git | Node.js 20.19+ 또는 22.12+, Bun, uv |
| 세션이 안고 시작하는 것 | PM 의 규칙, 그다음 이 저장소의 사실과 최신 사실. 예산 안에서 | 지난 관찰 기록의 간추린 목록. 자세한 것은 필요할 때 불러온다 |
| 당신이 정한 규칙 | `rules.md`: 그 PM 의 모든 세션이 본다 | My Rules: 일하는 방식에서 규칙을 제안하고, 승인한 것을 Claude Code 에 넣는다 |
| 검색 | `oke recall`: 단어, 그리고 선택으로 로컬 다국어 임베딩 | MCP 검색 도구: SQLite FTS5 와 Chroma |
| 다른 에이전트 | PM 을 `AGENTS.md` 로 내보내 Codex, Cursor 등에 | Codex 등 여러 에이전트에 설치 |
| 검색 벤치마크 (LOCOMO, claude-mem 의 평가) | recall@10 0.65 | recall@10 0.56 (발표치) |

## Team mode (실험 기능): Claude 세션들의 팀

`/oke:team` 은 세션을 **orchestrator** 로 바꾼다. 원하는 것을 말하면, job 마다 자기 git worktree 에서 일하는 **PM 세션** 을 따로 띄우고, PM 은 **worker** 와 **reviewer** subagent 를 돌려 결과를 보고한다. 당신은 설계를 승인하고, 결과를 어떻게 할지 고른다: merge, PR, 그대로 두기. 모든 역할이 기본 모드와 같은 기억으로 배운다.

<p align="center">
  <img src="docs/figures/team-herdr.ko.svg" alt="herdr 의 team mode: 당신이 대화하는 orchestrator, 자기 worktree 에서 일하는 job 별 PM, 각 에이전트의 상태를 보여 주는 사이드바" width="100%">
</p>

board (`/oke:board`) 는 모든 job 을 한눈에 보여 준다: 어디까지 왔는지, 무엇이 당신을 기다리는지, 누가 일하는지.

<p align="center">
  <img src="docs/figures/board.svg" alt="OKe board: job 마다 단계 막대, 당신을 기다리는 job, job 의 PM, worker, reviewer" width="560">
</p>

[herdr](https://herdr.dev) 에서 가장 잘 돈다: job PM 마다 자기 탭이 생긴다. 일반 터미널에서도 된다. 자세히: [docs/team-mode.md](docs/team-mode.md).

## 개인정보와 비용

- OKe 가 보관하는 것은 모두 내 컴퓨터의 `~/.oke` 에 있는 평범한 markdown 이다.
- 학습은 내 Claude 계정으로 돌린다. 세션당 2센트 정도이고, 하루 $2 를 넘으면 그날은 멈춘다.
- 비밀번호, 토큰, 키는 저장하지 않고, 학습 모델에 넘기기 전에 지운다. 그 밖에 읽히고 싶지 않은 것은 `<private>...</private>` 로 감싸면 OKe 가 읽지 않는다. assistant 가 그 글을 다시 말해도 마찬가지다.

## 더 보기

- [작동 방식, 모든 설정, 오프라인 설치](docs/basic-mode.ko.md)
- [Team mode](docs/team-mode.md)
- `/oke:automate`: 정해진 시간에 프롬프트 실행
