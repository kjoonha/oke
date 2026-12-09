<h1 align="center">OKe</h1>

<p align="center">
  <a href="README.md">English</a> | <b>한국어</b>
</p>

<p align="center">
  <a href="https://github.com/kjoonha/oke/actions/workflows/ci.yml"><img src="https://github.com/kjoonha/oke/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <img src="https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fraw.githubusercontent.com%2Fkjoonha%2Foke%2Fmain%2Foke%2F.claude-plugin%2Fplugin.json&query=%24.version&label=version&color=7a4fd1" alt="version">
  <a href="https://github.com/kjoonha/oke/stargazers"><img src="https://img.shields.io/github/stars/kjoonha/oke?style=flat&logo=github" alt="GitHub stars"></a>
  <a href="https://github.com/kjoonha/oke/commits/main"><img src="https://img.shields.io/github/last-commit/kjoonha/oke" alt="last commit"></a>
  <img src="https://img.shields.io/badge/Claude%20Code-plugin-d97757" alt="Claude Code plugin">
  <img src="https://img.shields.io/badge/python-3.8%2B%20stdlib%20only-3776ab?logo=python&logoColor=white" alt="Python 3.8+, stdlib only">
  <img src="https://img.shields.io/badge/platform-Linux%20%7C%20macOS%20%7C%20Windows-555" alt="Linux | macOS | Windows">
</p>

<p align="center">
  <img src="docs/oke-band.svg" alt="OKe 캐릭터들이 일하는 모습: disco, slime, mushroom theme 의 orchestrator, PM, worker, reviewer">
</p>

<p align="center">
  <b>쓸수록 그 일을 더 잘 아는 Claude.</b><br>
  OKe 는 폴더가 아니라 역할 (PM) 단위로 기억한다. 한 역할의 세션들이 배운 것을 그 역할의 다음 세션이 모두 안고 시작한다.
</p>

## 이런 모습이다

```
세션 1, ~/work/api 에서 PM "backend" 로 일하는 중
  테스트가 실패한다: 먼저 `docker compose up db` 가 필요하다고 Claude 에게 알려 준다.
  띠:  ✦ backend · learned 1 today

세션 2, 며칠 뒤 다른 폴더, "backend" 로 일하는 새 세션
  Claude 가 테스트 전에 DB 를 먼저 띄운다. 묻지도, 되풀이하지도 않았다.
```

배운 내용은 채팅에 나오지 않는다. 프롬프트 위의 띠, statusline, `/oke:memory` 에서 볼 수 있다.

## Claude Code 기본 memory 와 다른 점

| | 기본 memory | OKe |
|---|---|---|
| 단위 | 프로젝트 폴더 | 역할 (PM): 이름, soul, memory |
| 쓰는 쪽 | 일하는 agent 본인 | hook 과 별도의 추출기, 그 뒤 curator |
| 관리 | 없음 | 용량 상한, 중복 거절, 틀린 것으로 드러난 항목 제거, 비밀 값 거절 |
| 세션 간 | 시작할 때 읽음 | 같은 PM 의 세션들이 실시간으로 공유 (새로 배운 것은 다음 프롬프트에 도착) |
| 제어 | 파일을 직접 고침 | `/oke:memory` (잊기, 되돌리기, 출처, 멈춤, 폴더 제외), 띠의 ✕ |
| 옮기기 | 파일 복사 | `oke pm export`, `oke pm import` |

## 설치

```
claude plugin marketplace add kjoonha/oke
claude plugin install oke@oke
```

Claude Code 2.1.322 이상, Python 3.8 이상 (표준 라이브러리만), git 이 필요하다. 업데이트는 `claude plugin marketplace update oke` 다음 `claude plugin update oke@oke`. 인터넷이 없는 곳은 [오프라인 설치](docs/basic-mode.ko.md) 를 본다.

## 쓰는 법

따로 실행할 것은 없다. 늘 하던 대로 일한다.

1. **OKe 는 뒤에서 배운다.** 세션이 끝나거나, compact 하거나, 길어지면 hook 이 작은 모델에게 세션을 읽혀 다음 세션이 알아야 할 것만 남긴다: 빌드와 테스트 명령, 관례, 함정, 사용자의 정정, 되풀이할 작업의 절차. 일회성 작업은 담지 않는다. 무언가를 가르친 첫 세션이 첫 PM (`backend` 같은 이름 붙은 역할) 을 만든다.
2. **그 폴더의 다음 세션은 그 PM 으로 시작한다.** 프롬프트 위의 띠가 한 번 알려 주고 (`✦ working as backend, this folder's PM`), Claude 는 그 PM 이 아는 것을 안고 시작한다. 아직 PM 이 없는 폴더에서는 Claude 가 요청에 맞는 PM 을 고르거나 그냥 일한다.
3. **한 PM 의 세션들은 실시간으로 나눈다.** 한 세션에서 배운 것이 같은 PM 의 다른 세션에 다음 프롬프트와 함께 도착한다. 폴더가 달라도 된다.

## 보고 다루기

- **띠**: 프롬프트 위의 `✦ backend · learned 3 today`. 누르면 최근 사실이 펼쳐지고, 옆의 ✕ 로 잊게 한다.
- **`/oke:memory`**: 최근 사실과 오늘 비용. `/oke:memory forget <글>`, `undo` (가장 최근 추출 되돌리기), `why <글>` (언제 어느 세션에서 왔는지, 그 파일이 아직 맞는지), `pause` 와 `resume`, `exclude` (이 폴더의 세션은 읽지 않기).
- **`/oke:hire <역할>`**: 역할에 맞는 PM 을 직접 만들거나, 이미 있는 것을 찾는다.
- wiki 는 `~/.oke/wiki` 의 평범한 markdown 이다: 읽고, 고치고, `oke pm export` 로 동료에게 넘길 수 있다.

## 개인정보와 비용

- **무엇을 읽나.** 요약한 대화 기록 (사용자의 말, Claude 의 말, 도구 호출마다 한 줄, 도구 출력은 자름) 을 사용자 자신의 Claude 계정으로 도구 없이 `claude -p` 에 보낸다. 그 밖에는 아무것도 컴퓨터 밖으로 나가지 않고, OKe 가 남기는 것은 모두 `~/.oke` 의 파일이다.
- **절대 남기지 않는 것.** 비밀 값 (토큰, 키, 비밀번호, 비밀번호가 든 URL) 과 프롬프트 인젝션처럼 읽히는 글은 거절한다. 사실에는 비밀이 어디 있는지만 적고, 비밀 자체는 적지 않는다.
- **보지 않는 곳.** `/oke:memory exclude` 로 폴더 (고객사 저장소 같은) 를 빼면 그 세션은 읽지 않는다. `/oke:memory pause` 는 학습을 모두 멈춘다.
- **비용.** 기본 `sonnet` 으로 추출 한 번에 약 2센트다. 빈 세션이나 한 줄짜리 세션은 0원이다. 그날 비용이 `learn.daily_usd` (기본 $2.00) 에 닿으면 그날은 더 배우지 않고, 띠가 오늘 비용을 보여 준다.

## 도움이 되나?

작은 저장소 다섯 개에 프로젝트마다 함정이 하나씩 숨어 있다 (테스트에 환경 변수가 필요하다, 진짜 테스트는 따로 도는 runner 가 있다, 파일을 다시 생성해야 한다, 한 번 말해 둔 logging 규칙). sonnet 으로 새 세션을 15번 돌렸을 때, 이전 세션이 배웠을 한 줄을 안고 시작한 세션은 15개를 모두 통과했고, 함정에 한 번도 빠지지 않았으며, 평균 6.5 턴이 걸렸다. 그 한 줄이 없으면 14개를 통과했고, 4번 함정에 빠졌으며, 8.1 턴이 걸렸다. 표본이 작다: [bench/memory/RESULTS.md](bench/memory/RESULTS.md).

## 더 보기

- **[기본 모드 자세히](docs/basic-mode.ko.md)**: PM 묶기, 추출기와 curator, 출처, PM 공유, 모든 설정, 오프라인 설치.
- **예약 실행**: `/oke:automate` 는 정한 주기 (`daily 09:00`, `every 2h`, ...) 마다 한 폴더에서 프롬프트를 백그라운드 세션으로 돌린다.
- **팀 모드 (실험)**: `/oke:team` 은 세션을 orchestrator 로 바꿔, 여러 PM 을 동시에 돌리고 job 마다 worker 세션과 reviewer 세션을 둔다. PM 과 wiki 는 기본 모드와 같다. [docs/team-mode.md](docs/team-mode.md) 를 본다.

## 개발

```
cd oke/bin && python -m unittest discover -p "test_*.py"   # CLI 와 runtime 테스트
claude plugin test oke                                     # mod (띠, 보드, watch) 테스트
python bench/memory/eval.py outcome --dry-run              # memory bench (--dry-run 없으면 유료)
```

`oke/bin/oke.py` 가 명령줄이다: 기본 모드 명령은 `core.py`, `basic.py`, `learn.py` 만으로 돌고, 팀 모드는 `team.py` 에 있다.
