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
  <img src="https://img.shields.io/badge/platform-Linux%20%7C%20Windows-555" alt="Linux | Windows">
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

배운 내용은 채팅에 나오지 않는다. 띠, statusline, `oke learned`, 셸의 `oke board` 에서 볼 수 있다.

## Claude Code 기본 memory 와 다른 점

| | 기본 memory | OKe |
|---|---|---|
| 단위 | 프로젝트 폴더 | 역할 (PM): 이름, soul, memory |
| 쓰는 쪽 | 일하는 agent 본인 | hook 과 별도의 추출기, 그 뒤 curator |
| 관리 | 없음 | 용량 상한, 중복 거절, 틀린 것으로 드러난 항목 제거 |
| 세션 간 | 시작할 때 읽음 | 같은 PM 의 세션들이 실시간으로 공유 (새로 배운 것은 다음 프롬프트에 도착) |
| 제어 | 파일을 직접 고침 | `oke undo`, `oke forget`, 띠의 ✕ |
| 옮기기 | 파일 복사 | `oke pm export`, `oke pm import` |

## 필요한 것

- Claude Code 2.1.322 이상 (mod 를 지원하는 버전)
- Python 3.8 이상 (표준 라이브러리만 쓴다), git
- 기본 모드에는 herdr 이 필요 없다 (herdr 은 팀 모드를 돌리는 방법 중 하나다).

## 설치 (인터넷 되는 곳)

```
claude plugin marketplace add kjoonha/oke
claude plugin install oke@oke
```

업데이트: `claude plugin marketplace update oke` 뒤 `claude plugin update oke@oke`.

## 설치 (인터넷 없는 곳, ftp 반입)

인터넷 되는 곳에서 묶음 하나를 만든다. 설치물은 이 폴더뿐이다 (패키지, daemon, DB 없음). `core.autocrlf=false` 는 Windows 에서 만들어도 줄 끝을 LF 로 둔다.

```
git -c core.autocrlf=false archive --format=tar.gz -o oke.tar.gz HEAD .claude-plugin oke
```

반입한 곳에서 (Linux, tcsh 도 같다):

```
mkdir -p ~/.claude/plugins/marketplaces/oke && tar xzf oke.tar.gz -C ~/.claude/plugins/marketplaces/oke
claude plugin marketplace add ~/.claude/plugins/marketplaces/oke
claude plugin install oke@oke
```

GitHub 으로 받은 marketplace 와 같은 자리다. 플러그인은 이 폴더에서 읽히므로 지우지 않는다 (`claude plugin marketplace remove oke` 가 함께 지운다). 새 버전은 같은 폴더에 다시 풀고 `claude plugin marketplace update oke` 를 부른다.

## 기본 모드

아무 폴더에서 Claude Code 를 열면 된다. 따로 실행할 것은 없다. (아래의 `oke` 는 `python <플러그인 폴더>/bin/oke.py` 이고, Claude 가 알아서 실행한다.)

- **세션이 PM 을 고른다.** 세션이 시작되면 PM 목록 (이름과 soul) 이 보인다. 세션은 폴더만이 아니라 요청의 성격을 보고 어느 PM 이 맞는지 판단해 그 PM 에 스스로 묶이고 (`oke be <pm>`), 그 soul 과 memory 로 일하며, 어느 PM 으로 일하는지 한 줄로 알려 준다. 맞는 PM 이 없으면 그냥 일한다. 특정 PM 으로 일하라고 하면 그 PM 에 묶인다. `oke be --none --session <id>` 로 묶음을 푼다.
- **memory 는 agent 가 아니라 hook 이 키운다.** Stop hook (대화 기록이 `learn.every_kb` KB 늘 때마다), PreCompact, SessionEnd 가 백그라운드에서 추출기를 띄운다: `learn.model` 로 `claude -p` 를 도구 없이 돌려, 요약한 대화 기록을 읽게 한다. 추출기는 그 PM 의 다음 세션이 알아야 할 것을 제안한다: 빌드와 테스트 명령, 관례, 함정, 사용자의 정정, 되풀이할 작업의 절차. 일회성 작업은 담지 않는다. 그 PM 의 memory 와 모든 page 를 통째로 본다 (24,000자까지, 넘으면 세션에 가장 맞는 page 줄 40개). 그래서 세션이 열지 않은 page 의 줄도 고칠 수 있다. 쓰는 것은 curator 뿐이다: 중복, 상한을 넘는 글, 프롬프트 인젝션처럼 읽히는 글은 거절하고, 세션이 틀렸다고 보여 준 항목은 지운다 (추출 한 번에 최대 3개). hook 은 바로 돌아오며 턴을 막지 않는다.
- **PM 은 재사용된다.** 무언가를 배운 첫 세션에서 첫 PM 이 자동으로 만들어진다. 그 뒤에는 제안된 새 PM 을 soul 이 가까운 기존 PM 에 맞추고, 없을 때만 새로 만든다.
- **어디서 보나.** 프롬프트 위의 띠 (`✦ <pm> · learned N today`, 오늘 추출에 든 비용이 0 보다 크면 함께 표시. 누르면 최근 사실이 펼쳐진다), statusline 의 한 줄 (사용자의 `statusLine` 명령 출력 아래, `👤 <pm>  💬 <context 사용>%  🧠 <memory.md 사용>%  ✨ <오늘 배운 사실 수>`), 셸의 `oke board`, `oke learned` (`--pm`, `--since`, `--limit`, `--json`). `oke pm list --json` 은 PM 별 soul, memory 크기, 최근 사실을 준다.
- **되돌리기와 잊기.** `oke undo [--pm <pm>]` 은 가장 최근 추출이 쓴 것을 되돌린다 (그 뒤 파일이 바뀌었으면 거절한다). `oke forget "<글>" [--pm <pm>]` 은 그 글을 담은 memory 항목이나 page 한 줄을 지운다. 펼친 띠에서 사실 옆의 ✕ 는 `oke forget` 과 같다.
- **사실의 출처.** wiki 폴더마다 markdown 옆에 `.meta.json` 이 있다: page 별 사용 횟수, 그리고 curator 가 쓴 줄마다 언제 어느 세션에서 배웠는지, 사용자가 말한 것인지 세션이 본 것인지, 어느 repo 와 파일에 관한 것인지. 진실의 원천은 markdown 이고, `.meta.json` 을 지우면 횟수와 출처만 사라진다. `oke why "<글>" [--pm <pm>] [--json]` 은 그 기록과 파일이 아직 맞는지 보여 준다. 세션이 시작될 때 OKe 가 배운 뒤 파일이 바뀌었거나 없어졌거나 symbol 이 사라진 줄은 snapshot 에서 `[verify first: ...]` 가 붙는다 (page 줄은 짧은 `Verify first` 블록에). 검사는 파일을 읽기만 하며, 기록이 없는 줄과 import 한 줄은 표시하지 않는다. `oke pm export --no-provenance` 는 묶음에서 출처 기록을 뺀다.
- **`/oke:hire <역할>`.** 역할에 맞는 PM 을 찾는다: 그대로 쓰거나, 이름을 바꾸거나 (soul 도 고친다), 새로 만든다 (`oke pm add <name> --about "<soul>"`). 그리고 이 세션이 그 PM 으로 일할지 묻는다.
- **다른 PM 을 subagent 로.** PM 에 묶인 세션에서 요청에 다른 PM 의 이름을 말하면, 세션이 `oke be <pm> --subagent` 가 찍는 머리글 (soul 과 snapshot) 을 붙여 그 PM 을 subagent 로 돌린다. 그 subagent 가 배운 것은 그 PM 에 쌓인다.
- **다른 PM 의 페이지.** PM 에 묶인 세션은 다른 PM 마다 soul 한 줄과 페이지 목차를 받고 시작한다. 요청이 다른 PM 의 영역에 걸치면 맞는 페이지를 읽고 (`oke wiki read <page> --wiki <pm>`, 읽기만), 어느 PM 의 페이지를 읽었는지 한 줄로 알려 준다.
- **PM 공유.** `oke pm export <pm> [-o FILE]` 은 soul, memory, page 를 JSON 묶음 하나로 쓴다. `oke pm import <file|-> [--as <name>]` 은 묶음으로 PM 을 만들거나 보탠다. `oke pm import --from <CLAUDE.md|AGENTS.md|memory 폴더> [--as <name>] [--about "<soul>"] [--dry-run]` 은 기존 노트로 PM 을 시작시킨다: 모델이 오래 갈 사실만 골라 담고, `--dry-run` 은 쓰지 않고 골라낸 것만 보여 준다.
- **wiki.** `~/.oke/wiki` (`wiki_path`). PM 마다 `soul.md` (200자 이하), `memory.md` (짧은 사실, 2,200자 이하), `pages/<name>.md` (주제 하나씩, 6,000자 이하, `when:` 줄로 시작). 모든 PM 이 공유하는 `user.md` (사용자의 선호, 1,375자 이하). import 한 번에 page 50개, 항목 100개까지.
- **권한 guard 없음.** 기본 모드는 guard 를 더하지 않는다: 사용자의 권한 모드가 그대로 적용되고, OKe 는 세션에서 아무것도 거절하지 않는다.

## 예약 실행: `/oke:automate`

아무 세션에서 `/oke:automate` 를 부르고 무엇을 얼마나 자주 돌릴지 말한다. Claude 가 프롬프트, 폴더, 주기, 권한 모드, (원하면) 모델을 묻고 등록한다: Linux 와 macOS 는 `crontab`, Windows 는 작업 스케줄러 (`OKe` 폴더). 정한 시각마다 그 폴더에서 백그라운드 세션 (`claude --bg`, 이름 `auto-<name>-<MMDD-HHMMSS>`) 이 뜬다. `claude attach <session>` 으로 본다.

- 주기 (이 컴퓨터의 시각): `every 30m`, `every 2h`, `daily 09:00`, `weekdays 09:00`, `weekly mon,thu 09:00`, Windows 밖에서는 `cron <다섯 칸>`.
- 폴더는 Claude Code 가 이미 신뢰하는 곳이어야 한다: 백그라운드 세션은 신뢰 창에 답하지 못한다. 권한 창에도 아무도 답하지 않으며, 이전 실행이 아직 일하는 동안 다음 실행은 건너뛴다.
- 그 시각에 컴퓨터가 켜져 있어야 한다. Windows 는 사용자가 로그인해 있어야 한다.
- automation 하나는 폴더 `$OKE_HOME/automations/<name>/` 하나다. `oke automate list`, `oke automate run <name>`, `oke automate remove <name>` 은 셸에서도 된다.

## 설정: `~/.oke/config.json`

없어도 된다. 있으면 적은 값만 기본값을 덮어쓴다. OKe 는 파일을 `~/.oke` 에 둔다. 다른 폴더를 쓰려면 `~/.claude/settings.json` 의 `env` 에 `OKE_HOME` 을 넣는다.

```json
{
  "wiki_path": "~/.oke/wiki",
  "theme": "disco",
  "statusline": true,
  "learn": {"model": "sonnet", "every_kb": 200}
}
```

- `learn.model`: 세션을 읽고 사실을 제안하는 모델 (기본 `sonnet`. `opus`, `sonnet`, `haiku` 또는 전체 모델 id). `learn.every_kb`: Stop hook 이 세션 도중에 추출하기까지 대화 기록이 늘어야 하는 KB (기본 `200`). PreCompact 와 SessionEnd 는 항상 추출한다.
- `wiki_path`: wiki 를 두는 곳.
- `theme`: 프롬프트 위 띠의 캐릭터: `disco` (기본), `slime`, `mushroom`, `cute-dog`, `cute-cat`, `claude`, 여러 동물과 색 구성 (`tokyo-night`, `dracula`, `nord`, ...). 모르는 이름은 `disco` 가 된다. 색 구성 theme 은 보드 색도 바꾼다.
- `statusline`: `false` 면 statusline 에 OKe 줄을 넣지 않는다 (터미널에서만 그려진다). 그 줄은 사용자의 `statusLine` 명령 출력 아래에 붙고, 남는 줄이 없으면 마지막 줄 뒤에 붙으며, 폭이 모자라면 덜 중요한 항목부터 뺀다.
- `icons`: 그 줄의 아이콘: `emoji` (기본), `nerd` (Nerd Font 의 Font Awesome 글리프), `plain` (어느 글꼴에나 있는 문자).

팀 모드 키 (`models`, `lean_launch` 등) 는 [docs/team-mode.md](docs/team-mode.md) 에 있다.

## 팀 모드 (실험적)

`/oke:team` 은 세션을 orchestrator 로 바꿔, 여러 PM 을 한꺼번에 돌린다. PM 마다 별도 세션이고, job 마다 작업 세션 (worker) 과 리뷰 세션 (reviewer) 을 따로 띄운다. PM, wiki, 학습은 기본 모드와 같은 것을 쓴다. PM 은 herdr pane (herdr 0.9.5 이상) 에서 돌고, herdr 이 없으면 `claude --bg` 백그라운드 세션으로 돈다. 백그라운드 세션은 신뢰 창에 답하지 못하므로 `~/.oke` 와 job 이 일하는 git 체크아웃이나 폴더마다 한 번 `claude` 를 열어 신뢰를 수락해 둔다. 팀 모드는 agent 를 bypass 나 dontAsk 권한으로 띄우고, 안전 차단 (파괴적 git, PM 의 브랜치 전환, OKe 의 상태 파일) 을 둔다. job 이 무엇을 내놓을지는 사용자와 orchestrator 가 정한다: orchestrator 가 팝업으로 브레인스토밍하고, 설계를 쓰고, PM 이 먼저 읽게 한 뒤 승인을 받는다 (승인 / 승인하고 계획도 보기 / 수정 요청 / 나중에 결정). 요청이 다른 PM 의 영역에도 걸치면 PM 을 고르는 팝업에서 자문할 PM 도 묻는다: job 은 PM 하나의 job 하나로 남고, 그 PM 이 설계를 검토할 때와 계획할 때 자문 PM 에게 묻는다. 답은 계획의 `## Consult` 섹션에 남는다. 계획은 PM 이 직접 세우고 바로 작업으로 넘어간다. 계획은 보겠다고 했을 때만 보여 준다. normal 과 large job 은 테스트 먼저 (TDD) 로 하고 리뷰를 받는다. 모든 job 은 프로젝트의 전체 테스트를 돌리고 끝난다. `/oke:auto <요청>` 은 job 하나를 인계 전까지 아무것도 묻지 않고 돌린다 (push, merge, 삭제, 포기는 그래도 묻는다). orchestrator 는 공유 wiki 에 배우고, 모든 PM wiki 의 목차를 읽는다. OKe 는 시간으로만 감시한다: 답할 차례인 PM, 또는 job 의 worker 와 reviewer 가 `watch_minutes` (기본 10분) 동안 아무것도 하지 않으면 한 단계 위 (orchestrator, PM) 에 알리고, 원인을 찾아 조치하는 것은 그쪽이 한다. PM 의 pane 이나 실행 중인 worker, reviewer 에 직접 말을 걸 수 있다. `/oke:board` 는 기본 모드 세션을 포함해 어느 세션에서나 보드를 연다: PM 마다 그 job 들. 자세한 내용, 보드, 팀 설정은 [docs/team-mode.md](docs/team-mode.md) 에 있다.

## 개발

```
cd oke/bin && python -m unittest discover -p "test_*.py"   # CLI 와 runtime 테스트
claude plugin test oke                                     # mod (띠, 보드, 감시) 테스트
```
