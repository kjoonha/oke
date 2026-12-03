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
  <img src="https://img.shields.io/badge/python-3.6%2B%20stdlib%20only-3776ab?logo=python&logoColor=white" alt="Python 3.6+, stdlib only">
  <img src="https://img.shields.io/badge/platform-Linux%20%7C%20Windows-555" alt="Linux | Windows">
</p>

<p align="center">
  <img src="docs/oke-band.svg" alt="OKe 캐릭터들이 일하는 모습: disco, slime, mushroom theme 의 orchestrator, PM, worker, reviewer">
</p>

<p align="center">
  역할에 soul 과 자라는 memory 를 주는 Claude Code 플러그인.<br>
  역할은 PM 이다: 이름, <code>soul.md</code> (무엇을 위한 역할인지), 그 세션들이 배운 사실, 관례, 함정의 memory.<br>
  기본 모드는 명령이 필요 없다: OKe 를 설치하고 Claude 를 평소처럼 쓰면 된다.
</p>

## 필요한 것

- Claude Code 2.1.322 이상 (mod 를 지원하는 버전)
- herdr 0.9.5 이상 (`herdr agent start / prompt / wait` 가 있어야 한다), 또는 없으면 `claude --bg` 백그라운드 세션. 백그라운드 세션은 신뢰 창에 답하지 못하므로 OKe 홈 (`~/.oke`) 과 job 이 일하는 git 체크아웃이나 폴더마다 한 번 `claude` 를 열어 신뢰를 수락해 둔다
- Python 3.6 이상 (표준 라이브러리만 쓴다), git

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

아무 폴더에서나 Claude Code 를 켠다. 실행할 것은 없다.

- **세션이 PM 을 고른다.** 세션이 시작되면 세션이 PM 명단 (이름과 soul) 을 본다. 폴더만 보지 않고 요청의 성격으로 어느 PM 이 맞는지 판단해 그 PM 에 스스로 묶이고 (`oke be <pm>`), 그 soul 과 memory 로 일하며, 어느 PM 으로 일하는지 한 줄로 알린다. 맞는 PM 이 없으면 그냥 일한다. 특정 PM 으로 일하라고 하면 그 PM 에 묶인다. PM 이 하나도 없으면 세션 id 만 본다. `oke be --none --session <id>` 가 세션의 묶임을 푼다.
- **memory 는 agent 가 아니라 hook 이 키운다.** Stop hook (transcript 가 `learn.every_kb` KB, 기본 200, 늘 때마다), PreCompact, SessionEnd 가 백그라운드에서 추출기를 띄운다: `claude -p` 가 `learn.model` (기본 `sonnet`) 로, 도구 없이 요약한 transcript 와 세션이 연 그 PM 의 페이지의 현재 내용 (세션에서 틀렸다고 드러난 줄은 그 자리에서 고친다) 을 읽고 그 PM 의 다음 세션이 알아야 할 것 (빌드와 테스트 명령, 관례, 함정, 사용자의 정정, 다시 할 작업의 절차. 절차는 `when:` 줄이 그 작업을 가리키는 페이지가 된다. 일회성 작업 이야기는 아님) 을 제안한다. curator 만 쓴다. 사실은 `~/.oke/wiki` (`wiki_path`) 의 PM wiki 에 들어간다: `soul.md`, `memory.md` (짧은 사실, 2,200 자까지), `pages/<이름>.md` (주제 하나씩), 모든 PM 이 같이 쓰는 `user.md` (사용자의 선호). 세션에서 틀렸거나 더는 맞지 않는다고 드러난 항목은 지운다 (추출기가 지목하고, 한 번에 3 개까지). band 에는 `removed: ...` 로 보인다. 페이지에 쓴 것은 band (와 `learned.log`) 에 한 줄로 보인다: 새 페이지는 `page <이름>.md: <when: 줄> (N lines)`, 줄을 더한 경우는 `page <이름>.md: <첫 새 줄> (+N lines)`. 중복, 한도를 넘는 쓰기, prompt injection 처럼 읽히는 글은 거절한다. hook 은 바로 돌아오고 사용자의 턴을 막지 않는다.
- **PM 은 다시 쓴다.** 첫 PM 은 무엇인가를 가르쳐 준 첫 세션에서 자동으로 만들어진다. 그 뒤 curator 는 새 PM 제안이 soul 이 비슷한 기존 PM 이면 그 PM 으로 돌리고, 맞는 것이 없을 때만 새로 만든다.
- **세션끼리 나눈다.** 같은 PM 에 묶인 다른 세션은 그 PM 이 다른 곳에서 배운 것 (최근 열 개까지) 을 다음 프롬프트와 함께 받는다.
- **어디서 보나.** 묶인 세션의 프롬프트 위 띠 줄 (`✦ <pm> · learned N today`. 누르면 최근 사실이 펼쳐진다), `/oke:board` (와 `oke board`) 가 PM 마다 최근 배운 것을 보여 주고, 셸에서는 `oke learned` (`--pm`, `--since`, `--limit`, `--json`). `oke pm list --json` 은 PM 마다 soul, memory 크기, 최근 배운 것을 준다.
- **다른 PM 을 subagent 로.** PM 에 묶인 세션에서 요청에 다른 PM 을 이름으로 부르면 세션이 그 PM 을 subagent 로 돌린다. `oke be <pm> --subagent` 가 찍는 머리말 (soul 과 snapshot) 을 Agent 프롬프트 맨 위에 둔다. 그 subagent 가 배운 것은 그 PM 에게 간다.
- **`/oke:hire <role>`.** 그 역할에 맞는 PM 을 찾는다. 있으면 그대로 쓸지, 이름을 바꾸고 soul 을 고칠지, 새로 만들지 묻고, 없으면 만든다 (`oke pm add <name> --about "<soul>"`). 그다음 이 세션이 그 PM 으로 일할지 묻는다.
- **권한 guard 는 없다.** 기본 모드는 아무것도 더하지 않는다: 사용자의 권한 모드가 그대로 적용되고, OKe 는 세션에서 아무것도 거절하지 않는다.

## 팀 모드

`/oke:team` 은 세션을 orchestrator 로 만든다. PM 여럿을 각자의 pane 에서 동시에 돌리고, PM 은 작업 subagent 와 리뷰 subagent 를 쓴다. PM 이 없어도 된다: orchestrator 가 첫 PM 을 직접 만든다. 팀 모드의 agent 도 기본 모드와 같은 hook 으로 배운다: PM 의 세션과 그 작업 subagent 가 그 PM 에게 배우고 (계획, 리뷰, 조사 subagent 는 배우지 않는다), orchestrator 는 아무것도 배우지 않는다.

팀 모드는 배경 agent 가 많아도 권한 창이 쏟아지지 않도록 agent 를 bypass 나 dontAsk 권한으로 띄운다. 그 대신 hook 이 모든 팀 모드 세션 (orchestrator 와 PM, 그리고 그 subagent. role 이 없는 세션은 OKe 가 아무것도 막지 않는다) 에서 안전 차단 두 가지를 둔다:

- **작업을 지우는 git.** 강제, 삭제, mirror, prune push, `reset --hard` 와 `--merge`, 강제 `clean`, `checkout -f`, `switch -f`, `branch -D`, `stash drop` 과 `stash clear`, `update-ref -d`, `filter-branch`, `filter-repo`, `worktree remove --force` 는 orchestrator 와 PM 자신에게 (그리고 아직 역할이 없는 OKe 가 띄운 세션에게) Bash 와 PowerShell 에서 거절된다. job 의 작업 subagent 는 어느 것도 거절되지 않는다. orchestrator 는 commit, revert, cherry-pick, merge, `am`, rebase 를 하지 않고, PM 은 커밋하지 않는다 (worktree 의 rebase 는 한다). 사용자가 커밋을 부탁하면 job 의 작업 subagent 가 한다. PM 자신은 브랜치를 바꾸지 못한다 (`switch`, `checkout -b`). PM 의 다른 subagent (계획 fork, planner, researcher) 는 PM 과 같은 git 거절을 받고, 여기에 더해 다음도 거절된다: 상태를 바꾸는 git (`add`, `commit`, `checkout`, `restore`, `worktree add` 와 `remove`, config 쓰기, notes, `submodule`, `sparse-checkout`, 그리고 `list` 와 `show` 가 아닌 `stash`), 모든 push, 패키지 설치, `cmd /c`, `bash -c`, `powershell -c` 안에 감싼 git 이나 설치. 리뷰 subagent 는 모든 도구를 쓸 수 있다. 읽기 전용은 지침으로만 지키고, OKe 는 아무것도 거절하지 않는다.
- **사용자의 결정.** 승인을 사용자의 것으로 기록하는 모델의 명령 (`oke answered`, `oke job approve`) 은 거절된다. 승인은 사용자의 팝업 답만 한다.

<p align="center">
  <img src="docs/oke-org.svg" alt="조직도: 사용자는 orchestrator 와 대화하고, orchestrator 가 job 을 고른 PM 에 맡기고, PM 마다 자기 세션 안에 작업 subagent 와 리뷰 subagent 가 있다. 배정은 아래로, 보고는 위로 흐른다.">
</p>

### 시작과 관리

herdr pane 또는 일반 터미널에서 Claude Code 를 켜고 `/oke:team`. 그 세션이 orchestrator 가 된다. 하고 싶은 일을 말하면 된다. 세션이 끊겼으면 `/oke:resume`.

`oke status` 의 JSON 은 맨 위 키가 늘 다 있다 (`herdr`, `state_recovered`, `orchestrator_conflict`, `pms`, `jobs`, `orphan_job_dirs`, `kept_worktrees`. 없으면 빈 값이나 null). `oke status` (와 `oke board`) 는 어느 터미널에서나 된다: orchestrator 가 고른 runtime 을 읽는다. 그 runtime 의 터미널 밖 (예: OKe 가 herdr 에서 도는데 일반 셸) 에서는 보여 주기만 하고 아무것도 띄우지 못한다.

### 구성

PM 은 역할 (`backend`, `docs` 같은 이름) 이고 기본 모드의 PM 과 같다. 아직 PM 이 없으면 orchestrator 가 요청에서 첫 PM 을 직접 만들고 한 줄로 알린다. PM 은 이름일 뿐 폴더를 맡지 않는다. 사용자가 PM 이름을 대면 그 PM 에, 사용자가 말한 경로에서 일한 PM 이 하나뿐이면 그 PM 에 묻지 않고 맡긴다. 그 밖에는 orchestrator 가 어느 PM 에 맡길지 묻는다 (모든 PM 과 "새 PM". 그 경로에서 일한 적 있는 PM 을 추천). job 하나는 경로 하나 (git checkout 이나 일반 폴더) 만 바꾼다. 경로는 PM 이 계획하면서 찾는다: 사용자의 말, 자기 wiki, 자기 places (지난 job 들의 경로) 순서로 보고, 어디에도 없으면 사용자에게 묻는다. PM 세션은 파일 시스템 전체를 읽을 수 있어서 어디든 찾아볼 수 있고, 쓰기는 아래의 guard 가 허락하는 곳에만 한다. 여러 경로에 걸친 일은 PM 이 job 을 나누고, orchestrator 가 사용자에게 알린다. wiki 는 PM 마다 하나다 (`<wiki_path>/pms/<pm>/`).

wiki: PM 마다 자기 wiki (`<wiki_path>/pms/<pm>/`) 가 있고, orchestrator 는 공유 wiki (`<wiki_path>/shared/`) 를 맡는다. wiki 에는 `memory.md` (한 줄에 하나씩 짧은 사실, 모두 2,200 자까지), `pages/<이름>.md` (주제 하나씩, 6,000 자까지, 첫 줄은 `when: <언제 읽는지>`), 그 줄들로 OKe 가 만드는 `index.md` 가 있다. PM 의 wiki 에는 그 PM 이 무엇을 하는지 사용자의 말로 적은 `soul.md` (`oke pm add <name> --about "..."`, 200 자까지. `oke pm soul` 로 바꾼다) 가, 공유 wiki 에는 사용자의 선호와 정정을 적는 `user.md` (1,375 자까지) 가 더 있다. wiki 는 `oke wiki` (`memory add|patch|remove`, `read`, `write`, `patch`, `archive`, `pin`) 로만 바뀐다. 한도를 넘는 쓰기 (지금 있는 것을 보여 준다), 비슷한 줄의 반복, prompt injection 처럼 읽히거나 보이지 않는 Unicode 가 든 글은 거절되고, 바뀐 것은 `log.md` 에 한 줄씩 남는다. PM 의 세션들이 배운 것은 학습 hook 이 wiki 에 쓴다 (기본 모드 참조). 모든 세션의 배정 끝에는 wiki 의 snapshot (`user.md`, 두 `memory.md` 와 두 `index.md`, PM 에게는 `soul.md` 도) 이 붙고, 그 세션 동안 그대로다. 30 일 동안 어느 보고도 읽었다고 적지 않고 아무도 쓰지 않은 page 는 `oke job archive` 때와 하루 한 번 wiki 의 `.archive/` 로 옮겨진다 (pin 한 page 는 남는다).

작업 subagent (`oke:worker`) 와 리뷰 subagent (`oke:reviewer`) 는 모든 job 에서 PM 자신의 세션 안에서 돈다 (검사 명령이 있는 small job 에는 리뷰 subagent 가 없다). worker 나 reviewer pane 은 띄우지 않으므로 PM 마다 pane 은 하나다. 작업 subagent 는 사용자의 말, 계획, job 의 폴더를 받아 일하고 검사 명령을 돌린 뒤 답한다. 리뷰 subagent 는 diff 를 리뷰하고 답한다. OKe 는 각 답을 job 의 보고 (`jobs/<job>/<job>-w/report.md`, `jobs/<job>/<job>-rv/report.md`) 로 저장하고, subagent 의 id 를 job 과 함께 적어 둔다 (`oke status` 가 보여 준다). 그래서 mod 가 다시 읽혀도 guard 는 누가 쓸 수 있는지 안다. 작업 subagent 가 계획이 틀렸다고 보면 멈추고 답하고, PM 이 정한다. crash 뒤 다시 뜬 PM 은 옛 세션과 함께 끝난 subagent 의 job 을, 마지막 답이 말한 변경과 job 의 diff 를 준 새 subagent 로 이어 간다.

OKe 홈 안에서 PM 은 자기 폴더와 자기 열린 job 의 폴더 (`interview.json` 처럼 OKe 만 쓰는 파일은 제외) 와 OKe 의 `tmp/` 에만 Edit 나 Write 할 수 있고, wiki 에는 못 쓰며 (`oke wiki` 로 바꾼다), 자기 memory 폴더에는 언제나 쓸 수 있다. PM 의 작업 subagent 는 job 이 `working` 이나 `reviewing` 단계에 있는 동안 OKe 홈 안의 OKe 자신의 파일, wiki, OKe 만 쓰는 파일을 뺀 어디에나 쓴다. 시키면 커밋하고 평범한 push 를 하고, job 이 필요로 하면 파괴적 git 도 실행하지만 브랜치는 바꾸지 않는다. 리뷰 subagent 는 읽기 전용 명령만 돌리고, 자기 `jobs/<job>/<job>-rv/` 폴더에만 쓰며, agent 를 시작하지 않고, MCP 도구를 쓰지 않으며, 패키지를 설치하지 않고, GitHub 에 아무것도 올리지 않는다. PM 의 다른 subagent (계획 fork, planner, researcher, Explore, general-purpose) 는 쓰지 못한다. PM 의 subagent 는 작업이나 리뷰 subagent 를 스스로 띄우지 못한다: PM 만 띄운다. PM 자신과 orchestrator 의 Edit, Write, 흔한 Bash 쓰기 (redirect, `sed -i`, `tee`, `Set-Content`, `Out-File`, `cp` 나 `mv` 의 대상) 는 hook 이 막는다. job 의 범위는 그 경로이고, 폴더 job 이면 그 아래의 git 저장소와 밖으로 나가는 링크는 뺀다. 폴더 job 은 파일을 그 자리에서 바꾸고 백업은 없다. 위의 안전 차단 두 가지는 이 모두에 적용된다. OKe 는 스스로 커밋, merge, push 하지 않는다: job 의 변경은 일한 곳에 커밋 안 된 채로 남는다. 사용자가 커밋이나 push 를 부탁했을 때만 (job 을 맡길 때의 말이나 job 이 열려 있는 동안 나중에. job 이 끝난 뒤 부탁한 커밋은 새 small job, "commit job <job>'s changes" 가 된다), 리뷰를 통과한 뒤 PM 이 시키면 PM 의 작업 subagent 가 커밋하고 평범한 `git push` 로 push 한다. job 이 끝나면 변경이 어디 있는지 알려 준다: 폴더, 브랜치 (있으면), 바뀐 파일, 커밋됐는지.

job 이 내놓는 것은 리뷰를 통과한 변경 (job 의 checkout, 브랜치 `oke/<job>` 의 worktree, 또는 일반 폴더에 있다) 이나 답이다. OKe 는 사용자의 브랜치에 merge 하지 않는다: job 이 끝나면 orchestrator 가 변경이 어디 있는지와, worktree 면 커밋된 뒤 가져오는 명령 (`git merge oke/<job>`) 을 알려 준다. herdr 에서 worktree 는 `~/.herdr/worktrees/<저장소>-<경로 해시>/oke-<job>` 에 생기고 저장소 (사용자의 checkout) 안 pane 이 있는 workspace 에 job 이름을 단 탭으로 열린다 (그런 pane 이 없으면 PM 의 workspace, 그것도 없으면 새 workspace). worktree 와 브랜치는 남고, `oke job clean <job>` 이 지운다 (`git worktree remove` 와 `git branch -d` 를 실행하고, 바뀐 worktree 나 merge 안 된 브랜치는 git 의 거절 메시지를 그대로 전한다; `--force` 는 git 의 `--force` 와 `-D` 가 된다). 하다 보니 바꿀 것이 없는 job 은 리뷰 (모든 기준이 이미 맞는지 확인) 를 거쳐, 바꿀 것이 없었다고 알리며 끝난다.

job 이 일하는 곳은 PM 이 정하고 계획의 `## Workspace` 에 자유 글로 적는다. OKe 는 그것을 보여 줄 뿐 읽지 않으니 사용자는 승인 전에 본다: 폴더, 제자리 (main checkout 이나 사용자가 말한 linked worktree) 인지 새 worktree (브랜치 `oke/<job>`, 이전 job 을 잇는 일이면 그 브랜치에서 시작) 인지, 그리고 이유. 그 폴더에 사용자의 커밋 안 된 작업이 있거나 다른 열린 job 이 거기서 일하면 PM 은 새 worktree 를 고르거나 사용자에게 묻는다. OKe 는 한 폴더에서 제자리로 일하는 두 job 을 줄 세우지 않는다: brief 가 그 폴더에서 제자리로 일하는 다른 열린 job 을 적고, `job phase done` 은 그 job 의 수정도 리뷰 뒤의 변경으로 세며 그렇다고 말한다. 제자리에서 일할 때 사용자의 커밋 안 된 파일은 사용자의 것으로 남는다: 사용자가 부탁한 커밋에는 job 이 바꾼 파일만 들어간다. 리뷰는 job 이 바꾼 파일을 마지막 커밋과 비교하므로 (`git diff HEAD`) 그 파일 안의 사용자의 커밋 안 된 수정도 함께 보인다.

요청은 질문이든 변경이든 같은 흐름을 탄다. PM 이 읽기만 하며 조사하고 (계획이 승인되기 전에는 job 의 경로에서 아무것도 바뀔 수 없다), 답으로 끝내거나 (계획, 승인, worktree, 리뷰 없음) 변경을 계획한다. 계획을 사용자가 승인하면 작업 subagent 가 일하고 리뷰 subagent 가 리뷰하고 PM 이 끝났다고 알린다. "원인을 찾아서 고쳐" 는 묻지 않고 바로 계획으로 간다. PM 이 사용자에게 묻는 것은 사용자의 언어로, 하나씩 팝업으로 온다: 어느 job 인지 (사용자의 말로), 무엇을 정하는지, 선택지마다 고르면 어떻게 되는지. 선택지는 사용자가 얻는 것 (어느 파일이 어디서 바뀌는지, 커밋되는지) 으로 쓰고, OKe 설정이나 명령으로 쓰지 않는다. 사용자의 선택이 아니라 OKe 규칙이 일을 막으면 orchestrator 가 그렇다고 쉽게 말한다: OKe 관리자에게 알릴 버그다.

orchestrator 는 사용자의 말에 구체적인 것 (경로, 파일, 함수, 에러 문구, 명령, 번호 붙은 단계) 이 없고 묻지 말라는 말도 없을 때만, 크기와 상관없이 인터뷰한다. `oke job triage` 가 사용자의 말로 크기를 짐작한다: `quick:`, `simple:`, `tiny:`, `minor:`, `small:`, `just:`, `only:` 로 시작하거나, 오타, 이름 바꿔, 한 줄 (typo, rename, one-liner) 같은 말이 있으면 `small`. 리팩터, 마이그레이션, 구조, 전체 (refactor, migrate, architecture, entire codebase) 같은 말이 있거나 200 단어를 넘으면 `large`. 그 밖에는 짧은 요청도 `normal`. 크기는 PM 이 정한다: small 은 있는 파일 안에서 함수 하나 수준의 변경이고, 새 파일도, 새로 생기거나 바뀌는 인터페이스 (명령, 그 옵션이나 출력, API, 화면) 도 없다. 크기는 계획만 바꾼다: small job 은 planner 없이 PM 이 몇 줄짜리 계획을 직접 쓴다. 일은 크기와 상관없이 PM 의 작업 subagent 가 한다. normal, large job 과 계획에 검사 명령이 없는 small job 은 리뷰 subagent 가 리뷰한다. 검사 명령이 있는 small job 은 리뷰하지 않는다 (승인된 계획이 말하는 크기와 작업에 들어갈 때의 검사 명령이 기준이다: 승인된 job 은 small 이 되지 않고, 그 뒤 검사 명령이 바뀐 job 과, 변경이 파일을 추가하거나 20 줄을 넘게 더하고 빼는 job 도 리뷰한다): 작업 subagent 가 돌린 검사 명령이 검사이고, 그것이 명령의 통과를 보여 주는 Check output (마지막 줄 `exit code: 0`) 과 함께 done 으로 답하면 남은 일이 없을 때 (커밋 요청 없음, 변경 있음, 다른 PM 의 답 기다림 없음) OKe 가 PM 대신 job 을 done 으로 보고한다. 단 OKe 가 job 의 파일을 알 수 있어야 한다. job 자신의 worktree 에서는 바뀐 파일 전부다. 제자리에서 일하면 OKe 가 job 의 첫 작업 subagent 가 시작될 때 폴더를 적어 두고, 그 뒤 git 이 바뀌었다고 보여 주는 파일 중 그 전에 이미 바뀌어 있던 파일 중 그때 그대로인 것을 뺀 것이 job 의 파일이다 (OKe 가 그 파일마다 내용 해시를 적어 둔다: 그 뒤 바뀐 파일은 job 의 파일이고, reviewer 는 그 diff 에 이전 변경도 들어 있다고 듣는다. 그런 파일이 마지막 커밋 그대로 돌아가 있으면 OKe 는 알 수 없으므로 PM 이 보고한다. OKe 가 폴더를 적어 두기 전에 이미 일한 job, 그리고 같은 폴더에서 다른 열린 job 이 제자리에서 일하는 동안이나, job 의 작업이 시작된 뒤 다른 job 이 거기서 일했을 때도 그렇다). 이런 job 은 명령의 통과를 보여 주는 그 Check output 이 있어야만 끝난다. 검사가 통과하지 않은 job 은, job 이 만든 실패가 아니어도, 리뷰가 통과한 뒤에 끝난다.

계획이 사용자에게 가기 전에 OKe 가 확인한다 (확인 명령, 수락 기준, 경로, 그리고 다른 PM 의 코드가 쓰는 것을 바꾸면 그 PM 들에게 물었는지). 하나라도 빠진 계획은 PM 에게 돌려보낸다. 승인을 기다리는 계획은 orchestrator 로만 온다: orchestrator 가 계획의 brief 를 채팅에 보여 주고 팝업으로 묻는다. 승인은 사용자만 한다: 팝업에 답하면 mod 가 `oke answered` 를 OKe 의 mod 만 메모리에 가진 토큰과 함께 실행한다. OKe 는 토큰의 해시만 적어 두고 토큰 없는 이 명령을 거절하므로, 모델의 셸은 이것을 실행하지 못한다. 팝업의 답은 그 팝업이 보여 준 계획 (질문이 job 을 이름으로 부른 것) 만, 그때의 모습 그대로 승인한다. 같은 세션으로 Claude Code 를 다시 띄우면 (`--resume`) mod 는 새 토큰을 갖고, 첫 tick 이 옛 토큰 대신 그것을 적는다. 승인 팝업의 선택지: 승인, "승인하고 이 job 은 더 묻지 않기", PM pane 에서 상의. 바꾸고 싶은 것은 Other 에 쓴다: 바로 PM 에게 가고, PM 이 계획을 고친다. "더 묻지 않기" (`oke job auto <job>`. 요청에 묻지 말라는 뜻이 있다고 orchestrator 가 사용자의 말에서 판단하면, 표현이 어떻든 팝업 없이 바로 켠다. `auto:` 로 시작하는 프롬프트는 언제나 그렇게 본다. "확인 없이 삭제되는 버그" 처럼 프로그램을 설명하는 말은 해당하지 않는다) 를 켜면 그 job 의 그 뒤 계획 승인과 추천 선택지가 있는 PM 질문은 묻지 않고 처리하고 한 줄로 알린다 (그런 계획은 PM 이 보고하는 즉시 OKe 가 사용자의 승인으로 직접 PM 에게 넘겨 PM 이 같은 턴에 일을 시작하고, orchestrator 는 다음 프롬프트와 함께 그 사실을 듣는다). 추천 선택지가 없는 질문, 사용자 파일이나 리뷰 횟수를 묻는 질문, 권한 창, PR, 작업을 지우는 일은 여전히 묻는다. 보류나 완료가 아닌 job 이 모두 "더 묻지 않기" 인 PM 이 죽으면 (`gone`) `autonomy` `full` 처럼 한 번은 묻지 않고 되살린다. 묻지 말라는 요청은 통째로 맡겨진다: 인터뷰가 없고, job 이 PM 에게 가기 전의 팝업 (어느 PM, 새 PM) 은 모두 추천 선택지를 골라 한 줄로 알린다. PM 은 사용자의 말 그대로 계획하고, 무엇을 가정했는지 계획에 적는다.

PM 관리: "PM 추가", "PM <x> 이름 바꿔", "PM <x> 지워" 라고 말한다. 열린 job 이나 보류 job 이 있는 PM 은 그 job 들을 취소하는 데 동의해야 지운다 (wiki 는 `pms/<name>.removed-<time>` 으로 옮겨 둔다). 이름은 열린 job 이나 보류 job 이 있는 동안에만 못 바꾼다. 끝난 job 은 새 이름을 따라간다. 셸에서는 `oke pm list` 로 본다.

PM 은 계획 초안을 백그라운드의 자기 fork 에게 맡기고 (Agent 도구가 fork 를 거절하면 planner subagent, small job 은 직접 쓴다), 그것을 검토해 보고한다. agent 에게 가는 메시지는 그 agent 의 inbox (`$OKE_HOME/inbox/<agent>/`) 에서 기다리다가 그 agent 의 턴이 끝나는 즉시 입력된다. 백그라운드 subagent 나 작업이 아직 돌아도, 프롬프트 입력창에 무엇이 있어도 그렇다. PM 의 mod 는 자기 타이머로 10 초마다 inbox 를 본다. 30 초 넘게 기다린 메일은 `$OKE_HOME/inbox/<agent>/deliver.log` 에 무엇이 막는지 (PM 의 턴이 도는 중, Esc, API 오류 재시도, `oke tick` 실패나 지연) 한 줄을 남기고, 들어가면 또 한 줄을 남긴다. 2 분 기다린 메일은 보드의 PM 이름 아래 (`✉ mail to its PM waits 3m: <이유>`) 와 `oke status` (`mail waiting 3m (<이유>)`) 에 나온다. 그래서 한 job 의 리뷰를 돌리는 PM 도 다음 job 을 바로 받는다. PM 은 skill 과 상시 assignment 를 system prompt 에 담고, 첫 job 의 메시지를 첫 프롬프트에 담고 시작하므로 첫 턴부터 그 job 을 한다. job 의 assignment 를 가리키는 메시지는 그 내용을 함께 가져가므로 (계획이면 intake 와 job 의 경로도) PM 이 먼저 읽을 필요가 없다. 계획 메시지는 intake (1,500 자까지, 넘으면 그 위치), 경로, 크기 짐작을 메시지 자체에 담는다. PM 의 pane 에 입력되거나 첫 프롬프트로 가도 그렇다. orchestrator 의 mod 가 열린 job 이 있는 모든 PM 을 기다리고, 각 wait 가 돌려준 것을 큐 (`oke pending --full`: 계획마다 brief, 보고마다 본문) 와 함께 orchestrator 에게 건넨다. job 의 보고를 남기지 않고 턴을 끝내거나 OKe 가 읽을 수 없는 보고를 쓴 PM 에게는 OKe 가 직접 한 번 알린다 (`Job <job>: continue`, 또는 무엇을 다시 쓸지). orchestrator 는 그래도 안 될 때만 듣는다. PM 이 job 의 subagent 를 시작하거나 (subagent 프롬프트는 모두 job 을 밝힌다) 그것에 메시지를 쓰면 OKe 가 PM 의 `waiting` 보고를 대신 쓰고, 계획의 경로와 크기를 기록해 `done` 보고를 쓰며 (`oke job planned`), PM 이 reviewer 를 부를 때 (`Review job <job>.`, 프롬프트에 파일과 이전 지적. job 의 리뷰 subagent 가 아직 답하지 않았으면 거절된다) 리뷰 회차마다 diff 의 내용, 새 파일 전체, 작업 subagent 의 마지막 Check output (각각 크기 상한에서 잘리고, 나머지를 Read 할 파일을 알려 준다), 이전 지적을 담은 assignment 를 쓴다. 작업 subagent 가 done 으로 답했고 job 에 리뷰가 필요하면 (Check 명령이 있는 small job 이 아니고, Check output 이 있고, 바꿀 것이 없었다는 답이 아니고, 마지막 리뷰가 통과하지 않았고, 회차 한도 안이면) OKe 가 그 회차를 직접 쓰고 (`oke job autoreview`: git 이 보여 주는 job 이 바꾼 파일, 마지막 리뷰의 지적과 작업 subagent 의 답, 사용자의 말의 언어) reviewer 를 시작하므로, 작업 답이 PM 을 깨우지 않는다. OKe 가 job 의 파일을 알 수 없거나 job 이 아무 파일도 바꾸지 않았으면 작업 답은 PM 에게 간다. 그 프롬프트는 사용자의 말의 문자가 보여 주면 그 언어를 이름으로 (Korean, Japanese, ...) 알려 주고, 답이 시작할 세 줄 (`type: done`, `seq: <회차>`, `---`) 을 알려 준다. `verdict:` 줄부터 시작하는 답도 그 줄들을 붙여 리뷰로 저장한다. OKe 가 시작한 리뷰는 PM 에게 완료 알림을 보내지 않는다: OKe 가 리뷰의 답으로 job 을 끝내지 못하면 (changes, 거절, 읽을 수 있는 보고 없음, 오류), OKe 가 보고의 경로, verdict, job 을 끝내지 못한 이유 (또는 받은 답 그대로) 를 담은 프롬프트를 PM 에게 입력한다. PM 이 쉬고 있으면 바로, 아니면 그 턴이 끝날 때. OKe 가 PM 에게 남긴 노트는 OKe 가 입력하는 모든 프롬프트의 본문에 함께 간다. 보고가 이미 끝난 subagent 를 기다리는 PM 은 1 분 뒤 자기 mod 가 깨우고, 3 분 뒤 orchestrator 의 wait 가 알리며 (그래도 안 될 때만 `stalled again <job> <id>`), 5 분 뒤 orchestrator 의 큐에 `stalled` 로 나온다. orchestrator 는 job 을 명령 하나로 넘기고 (`oke job give <job> <kind>`: phase, assignment, PM 실행, 메시지) 하나로 끝낸다 (`oke job finish`). `job finish` 가 받는 done 보고 (리뷰가 통과했거나 answer) 는 orchestrator 의 wait 가 보는 즉시 OKe 가 직접 끝내고, 사용자에게 전할 보고를 orchestrator 에게 넘긴다. orchestrator 의 턴이 도는 중에 오면 그 턴이 끝난 뒤에 전한다 (사용자가 입력 중이면 그 프롬프트에 붙인다).

검사: 계획에는 번호 붙은 수용 기준 (`## Acceptance criteria`) 과 검사 명령 하나 (`## Check command`, 백틱 안) 가 있다. 명령으로 검사할 수 없는 변경이면 `none (<이유>)` 라고 쓴다: 그때는 아무 명령도 돌지 않고, 리뷰가 모든 기준을 매긴 결과가 검사다. reviewer 는 기준마다 `VERIFIED`, `PARTIAL`, `MISSING` 중 하나를 근거와 함께 매기고, `PARTIAL` 이나 `MISSING` 이 하나라도 있으면 다시 일하게 된다. reviewer 는 기준 밖으로도 변경이 튼튼한지 읽는다. 지적은 `[important]` (틀린 동작, 빠진 요구, 테스트 없는 위험한 분기, 다루지 않은 경계 경우나 입력, 오류를 잃거나 숨기는 실패 경로, 새 로직에 빠진 테스트), `[suggest]` (값싼 개선), `[pre-existing]` (변경이 만든 것이 아닌 문제. 완료 보고에 적힌다) 중 하나다. `[important]` 가 있으면 다시 일하게 되고 (그런 지적이 있는 `pass` 를 OKe 는 `changes` 로 읽는다), `[suggest]` 도 함께 가서 작업 subagent 가 작으면 고치고 아니면 이유를 말한다. 리뷰는 `[important]` 지적이 없을 때까지 job 마다 5 번까지 (`max_review_rounds`) 이고, 그 뒤나 같은 지적이 다시 나오면 PM 이 사용자에게 묻는다. reviewer 는 언제나 `models.reviewer` 로 돈다: PM 이 더 싼 model 을 고를 수 없다. 승인 질문은 어떻게 검사하는지 말한다: "checked by: `<명령>`" 또는 "리뷰로만 검사 (명령 없음): <이유>". 작업 subagent 가 자기 작업에서 검사 명령을 돌리고, 리뷰가 그 결과를 적는다 (`## Check command`). 그 결과는 아무도 다시 돌리지 않은 작업 subagent 의 주장이라, 리뷰어는 읽은 코드도 그것을 보여 줄 때만 기준을 `VERIFIED` 로 매긴다. 검사 명령의 출력이 실패를 보이면 `verdict: changes` 다. reviewer 는 읽기 전용이다: diff 를 읽고 읽기 전용 명령 (`git diff`, `git log` 등) 은 돌릴 수 있지만, 검사 명령은 돌리지 않고 아무것도 바꾸지 않는다. 검사 명령은 의존성을 설치하거나 바꾸면 안 된다. 리뷰가 통과하고 더 할 일이 없으면 (커밋이나 push 요청이 없으면) OKe 가 작업과 리뷰의 답으로 PM 의 완료 보고를 직접 써서, PM 은 그 때문에 깨지 않는다. job 은 마지막 리뷰가 통과하고 (답으로 끝난 job 은 리뷰가 필요 없고, 검사 명령이 있는 small job 은 대신 작업 subagent 의 Check output 이 명령의 통과를 보여야 한다) 끝난다. 리뷰가 통과한 뒤 PM 과 작업 subagent 는 job 의 파일을 고치지 않는다: 그 뒤의 수정은 작은 것이라도 새 리뷰 라운드가 필요하다.

### 보드

보드 (`/oke:board`, 셸에서는 `oke board`, 모두 펼치려면 `oke board --full`) 맨 위에는 사용자를 기다리는 것이 있다: "To do for you: N approvals · N questions". 그 아래는 PM 별 섹션이다 (그 PM 이 최근 배운 것을 적은 `learned:` 줄이 맨 앞에 온다). 머리줄 (`▾ ▍<PM> PM●`) 을 누르면 섹션 전체가 한 줄로 접히고, 그 줄에 job 수, 지금 진행 중인 수, 사용자를 기다리는 수가 나온다 (접은 상태는 유지된다). PM 과 job 옆에는 지금 누가 일하는 동안 (PM 세션이나 job 의 작업·리뷰 subagent 가 도는 동안. 사용자를 기다리거나 보류 중일 때는 아님) spinner 가 돈다. 섹션 안에는 job 마다 카드가 있다: 첫 줄은 job 이름과 지금 단계가 얼마나 됐는지, 무엇을 기다리는지 (묻지 않고 승인하는 job 은 "⏵ auto"). 둘째 줄은 job 의 목표 한 줄 (Desired result 의 첫 줄). 진행 중인 job 에는 그 아래 "▸ now:" 줄에 지금 하는 일이 나온다 (그 job 에 대한 PM 의 진행 중 todo, 없으면 PM 이 기다리는 것, 없으면 PM `## Now` 의 그 job 줄). 끝난 job 에는 "✓ result:" 줄에 PM done 보고 `## Summary` 의 첫 줄이 나온다 (카드를 펼치면 전부). 그 다음 줄 "▸ You said" 를 누르면 사용자가 한 말이 펼쳐진다. 그 다음은 모든 단계 (`plan › approve › work › review › done`, 답변 job 은 `plan › answer › done`) 이고 지금 단계만 색이 칠해진다 (셸에서는 괄호). 카드를 펼치면 크기, 일하는 절대 경로, PM (비용과 todo), 작업 subagent 와 리뷰 subagent (도는 동안 working, 답한 뒤 off) 가 나온다. 셸에서는 사용자가 한 말을 100 자에서 자르고, 잘린 것이 있으면 마지막 줄이 `oke board --full` 을 알려 준다. 끝난 job 은 `done` 단계로 작업·리뷰 subagent (off) 와 함께 카드가 남고, 카드 오른쪽 위의 ✕ 를 누르면 (셸에서는 `oke job dismiss <job>`) 보드에서 빠진다. 보관 (archive) 은 그대로 남는다. 취소한 job 은 보드에서 바로 빠진다.

```
╭───────────────────────────────────────────────────────────╮
│ ✦ To do for you: 1 approval · 0 questions                 │
│ ▸ add a CSV export to the report page: approve the plan   │
╰───────────────────────────────────────────────────────────╯
▍backend PM○
╭───────────────────────────────────────────────────────────╮
│ csv-export · 3m approve the plan  ▸                       │
│ a CSV export on the report page                           │
│ ▸ You said                                                │
│ plan ›  approve  › work › review › done                   │
╰───────────────────────────────────────────────────────────╯
╭───────────────────────────────────────────────────────────╮
│ login-slow  ✓ done  ▸                                  ✕  │
│ why the login takes five seconds                          │
│ ✓ result: a cache miss on every request; fixed in auth.ts │
│ ▸ You said                                                │
│ plan › answer ›  done                                     │
╰───────────────────────────────────────────────────────────╯
```

## 예약 실행: `/oke:automate`

아무 Claude Code 세션에서 `/oke:automate` 를 부르고 무엇을 얼마나 자주 돌릴지 말한다. Claude 가 프롬프트, 폴더, 주기, 권한 모드, (원하면) 모델을 묻고, 설정을 보여 준 뒤 등록한다: Linux 와 macOS 는 `crontab`, Windows 는 작업 스케줄러 (`OKe` 폴더). 정한 시각마다 그 폴더에서 저장된 프롬프트로 백그라운드 세션 (`claude --bg`, 이름 `auto-<name>-<MMDD-HHMMSS>`) 이 뜬다. `claude attach <session>` 으로 보거나 `claude agents` 로 목록을 본다.

- 주기 (이 컴퓨터의 시각): `every 30m`, `every 2h`, `daily 09:00`, `weekdays 09:00`, `weekly mon,thu 09:00`, Windows 밖에서는 `cron <다섯 칸>`.
- 폴더는 Claude Code 가 이미 신뢰하는 곳이어야 한다: 백그라운드 세션은 신뢰 창에 답하지 못한다.
- 예약 세션의 권한 창에는 아무도 답하지 않는다. 사용자 기본 권한 모드면 첫 권한 창에서 누가 attach 할 때까지 기다린다. 같은 automation 의 이전 실행이 아직 일하거나 기다리는 동안 다음 실행은 건너뛴다.
- 그 시각에 컴퓨터가 켜져 있어야 한다. Windows 는 사용자가 로그인해 있어야 한다 (배터리로 돌 때도 실행된다). Linux 와 macOS 에서는 등록할 때 셸의 PATH 와 locale 을 받고, Windows 에서는 사용자 로그인 환경을 받는다.
- automation 하나는 폴더 `$OKE_HOME/automations/<name>/` 하나다 (`automation.json`, `prompt.md`, 실행마다 (손으로 돌린 것도) 한 줄씩 쌓이는 `run.log`). `oke automate list`, `oke automate run <name>` (지금 한 번), `oke automate remove <name>` 은 셸에서도 된다.

## 설정: `~/.oke/config.json`

없어도 된다. 있으면 아래 값만 덮어쓴다.

OKe 는 파일을 `~/.oke` 에 둔다. 다른 폴더를 쓰려면 `~/.claude/settings.json` 의 `env` 에 `OKE_HOME` 을 넣는다 (`"env": {"OKE_HOME": "D:/oke"}`). 그러면 OKe 의 모든 agent 가 그 값을 받는다.

```json
{
  "autonomy": "balanced",
  "wiki_path": "~/.oke/wiki",
  "models": {"pm": "opus", "reviewer": "opus"},
  "interview_threshold": 0.2,
  "interview_max_rounds": 10,
  "lean_launch": true,
  "effort": {"pm": "high"},
  "theme": "disco",
  "learn": {"model": "sonnet", "every_kb": 200}
}
```

- `learn`: 세션에서 배우는 방법. `model`: 세션을 읽고 사실을 제안하는 model (기본 `sonnet`. `opus`, `sonnet`, `haiku` 또는 전체 model id). `every_kb`: Stop hook 이 세션 도중에 추출하기 전에 transcript 가 늘어야 하는 KB (기본 `200`). PreCompact 와 SessionEnd 는 언제나 추출한다.
- `theme`: 대화창 위 띠에 나오는 캐릭터. 역할마다 모양이나 색이 다르다.
  - `disco` (기본): 헤드폰 낀 블롭. orchestrator 보라, PM 파랑, worker 초록, reviewer 주황.
  - `slime`: 통통 뛰는 슬라임. orchestrator 초록, PM 파랑, worker 분홍, reviewer 노랑.
  - `mushroom`: 통통 뛰는 버섯. orchestrator 보라, PM 파랑, worker 주황, reviewer 초록.
  - `cute-dog` (귀가 처진 강아지), `cute-cat` (고양이): 꼬리를 흔들고 귀를 쫑긋하고 눈을 깜빡이며, 잘 때는 몸을 만다. 역할마다 털색이 다르다.
  - disco 색 (orchestrator 보라, PM 파랑, worker 초록, reviewer 주황): `ghost`, `robot`, `frog`, `penguin`, `bunny`, `bear`, `duck`, `octopus`, `alien`, `cactus`, `jellyfish`, `fox`, `panda`, `hamster`, `owl`, `whale`, `dino`, `star`, `pixel-heart`, `coffee`, `onigiri`, `axolotl`, `bee`, `snail`, `chick`, `sakura`.
  - `claude`: 팔과 다리 네 개가 달린 네모난 캐릭터. 일할 때 팔을 번쩍 든다. orchestrator Claude 주황, PM 파랑, worker 초록, reviewer 크림.
  - 색 변형: `pastel` (토끼), `candy` (하트), `ocean` (고래), `autumn` (여우), `midnight` (부엉이).
  - 컬러 스킴 (역할 색을 그 스킴의 팔레트에서 가져온다): `tokyo-night`, `catppuccin` (mocha), `github` (dark), `dracula`, `nord`, `gruvbox`, `solarized`, `one-dark`, `monokai`, `rose-pine`, `everforest`, `kanagawa`, `ayu`, `material`, `synthwave-84`.
  - 모르는 이름이면 `disco`.

- `autonomy`: `conservative` (PM 과 그 subagent 가 명령마다 승인을 묻고, PM 이 작업 subagent 의 질문에 스스로 답하지 않고 사용자에게 묻는다), `balanced` (기본), `full`. `full` 이면 orchestrator 가 계획을 묻지 않고 승인하고, 죽은 (`gone`) PM 을 한 번은 묻지 않고 다시 띄운다 (`oke revive <name> --auto`); 한 줄로 알려 준다. 그 뒤 아무 보고 없이 또 죽으면 묻는다 (resume / hold / cancel). hold 한 job 은 다시 띄우지 않는다. `conservative` 와 `balanced` 는 늘 묻는다.
- `lean_launch`: PM 을 사용자 plugin, hook, MCP 서버 없이 띄운다 (`--setting-sources project,local --strict-mcp-config`). 사용자 `settings.json` 에서 herdr hook 과 `env` 만 `~/.oke/lean-settings.json` 으로 옮긴다. 시작 context 가 약 76k 에서 40k token 으로 준다. 도구도 PM 의 핵심 도구만 켜고 (`--tools`, 시작 context 약 15k token) subagent 도 그것을 쓴다 (`oke.py extras` 가 더 쓸 수 있는 도구, MCP 서버, plugin 을 보여준다). PM 에게 개인 설정 전부가 필요하면 `false`.
- `models`: PM (`pm`) 과 그 리뷰 subagent (`reviewer`) 가 쓸 model. 기본 `opus`. 작업 subagent 는 PM 의 model 로, 또는 PM 이 넘긴 더 싼 model 로 돈다.
- `allowed_models`: assignment 의 `model:` 줄이 고를 수 있는 model. 목록에 없으면 `models` 의 역할 model 을 쓴다. 기본 `[]` (아무거나). 리뷰 subagent 는 PM 이 무엇을 넘기든 언제나 `models.reviewer` 로 돈다 (`opus`, `sonnet`, `haiku` 또는 전체 model id 를 그대로 쓴다).
- `effort`: 역할 (`pm`) 마다 effort 수준: `low`, `medium`, `high`, `xhigh`, `max`. `lean_launch` 이면 빠진 역할은 사용자 설정의 `effortLevel` 이 아니라 Claude Code 기본 effort 로 돈다. `lean_launch` 가 `false` 면 PM 이 사용자 설정을 읽는다.

- `compact_min_percent`: PM 이 한 task 의 보고를 쓰고 나면 mod 가 그 context 를 compact 하며 다음 일에 필요한 것 (기다리는 메일과, 아직 열려 있고 보류가 아닌 각 job. 방금 보고한 것도 포함) 만 남긴다. context 를 이 비율 이상 썼을 때만 한다. 기본 `30`. Claude Code 의 auto-compact 를 끄면 이것도 꺼진다.
- `merge_ignore_untracked`: job 의 변경으로 치지 않는 checkout 의 untracked 경로 (다른 도구의 상태 폴더 등). 기본 `[".omc/"]`. Python 캐시도 치지 않는다.
- `max_review_rounds`: PM 이 사용자에게 묻기 전까지 job 하나의 리뷰 횟수. 기본 `5`.
- `interview_threshold`, `interview_max_rounds`: 요청에 구체적인 것이 없을 때 orchestrator 가 하는 인터뷰 (`oke job triage` 가 알려 준다). 목표, 제약, 성공 기준을 0~1 로 매겨 모호도(`1 - 0.4 목표 - 0.3 제약 - 0.3 기준`)가 이 값 이하가 될 때까지, 가장 흐린 부분만 한 번에 하나씩 묻는다. 사용자가 "이만 계획" 을 고르거나 최대 횟수에 닿으면 끝난다.

설치 뒤 확인 순서는 `docs/work-checklist.md`.

## 토큰 사용

agent 의 mod 는 턴마다 (subagent 의 턴도 포함) agent 폴더의 `usage.csv` 에 한 줄을 더한다: 시각, model, input, output, cache read, cache write token. 열린 job 을 위해 일하는 PM 의 subagent (planner, researcher, 작업과 리뷰 subagent) 는 대신 job 의 폴더에 쓰고, job 의 archive 가 그것을 보관한다. orchestrator 는 `$OKE_HOME/usage.csv` 에 쓴다. `python oke/bin/oke.py cost [job]` 이 job (archive 된 것도), PM, orchestrator 별로 더해 준다.

## 개발

```
cd oke/bin && python -m unittest discover -p "test_*.py"   # CLI 와 runtime 테스트
claude plugin test oke                                     # mod (띠, 보드, git guard) 테스트
```
