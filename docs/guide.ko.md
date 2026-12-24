# OKe 안내서

<a href="guide.md">English</a> | <b>한국어</b>

OKe의 모든 것을 자세히. 짧은 소개는 [README](../README.ko.md)에.

## 무엇을 하나

이렇게 일하고 있을지도 모른다. Claude Code 세션 몇 개를 나란히 띄운다. 작업마다 하나, 각자 자기 worktree에서. 세션 사이를 오가며 어디까지 왔는지 보고 답한다. "승인", "커밋해", "이 방향으로 다시 해봐". 세션이 많아지면 이렇게 오가는 것이 일이 된다.

OKe가 그 오가는 일을 대신한다.

- 작업마다 **Claude Code 세션 하나와 git worktree 하나**를 만들고, 요청을 넣는다.
- 세션은 자기 맥락으로 일을 끝까지 한다. 설계, 코드, 테스트, 리뷰, 커밋, merge까지. 흐름은 [superpowers](https://github.com/obra/superpowers)를 그대로 따르고, 사람에게 묻듯 묻는다.
- **orchestrator**(내 Claude Code 세션 하나)가 스위치를 켠 세션을 **지켜본다**. 내가 탭을 지켜보듯이. 세션이 멈춰 물으면 물음을 읽고 나처럼 답한다. 스위치를 끈 세션은 건드리지 않고, 그 세션에는 내가 직접 답한다.
- **보드**에서 모든 세션을 한눈에 본다.

작업 세션은 평범한 Claude Code 세션이다. 언제든 열어서 직접 말할 수 있고, 내 말이 먼저다.

## 설치

필요한 것:

- Claude Code 2.1.348 이상. OKe가 기대는 기능: 세션 간 `SendMessage`(Windows는 2.1.239부터), `waitingFor`가 있는 `claude agents --json --all`(2.1.169), `AskUserQuestion`에 답하는 PreToolUse hook(2.1.85), 그리고 mod가 자기 세션 이름을 바꾸는 것(2.1.348에서 확인).
- Python 3.8 이상
- git
- [superpowers](https://github.com/obra/superpowers) 플러그인. 작업 세션이 이 흐름을 따른다. 없으면 `oke start`가 설치 안내와 함께 멈춘다.
  ```
  claude plugin install superpowers@claude-plugins-official
  ```
- [herdr](https://herdr.dev) 0.9.0 이상 또는 [herdr-app](https://github.com/herdrdev/herdr-app)(0.1.21, herdr-core 0.1.23으로 확인) (선택). 없으면 세션이 백그라운드로 뜬다.

그다음 OKe를 설치한다.

```
claude plugin marketplace add kjoonha/oke
claude plugin install oke@oke
```

OKe는 모델과 effort를 정하지 않는다. 작업 세션은 내 Claude Code 설정을 그대로 쓴다. 바꾸고 싶으면 그 세션에서 `/model`을 친다.

### 1.4로 올리기

`/oke:automate`(예약 실행)가 없어졌다. 쓰고 있었다면 업데이트하기 **전에** `oke automate list`로 보고 `oke automate remove <이름>`으로 지운다. 이미 업데이트했다면 남은 것을 직접 지운다. Linux와 macOS는 `crontab -e`에서 `# oke-automate:<이름>`으로 끝나는 줄, Windows는 작업 스케줄러의 `OKe` 폴더에 있는 작업이다.

### 0.9에서 올리는 경우

OKe 1.0은 한 가지만 한다. 작업 세션을 돌린다. 팀 모드는 없어졌다. 메모리 기능(`/oke:memory`, `/oke:hire`, PM, 학습)도 없어졌다. `~/.oke`의 옛 데이터는 그대로 둔다. OKe 1.0은 그것을 읽지 않는다. 필요 없으면 직접 지우면 된다.

## 세션 띄우기

아무 Claude Code 세션에서 `/oke:orchestrate`를 친다. 그 세션이 orchestrator가 되고, 이름이 `oke-orchestrator`로 바뀐다. 그다음 하고 싶은 일을 평소 말로 한다.

```
로그인 타임아웃 버그 고쳐 줘. 그리고 다른 세션으로 보고서 페이지에 CSV 내보내기를 넣어 줘.
```

작업마다 세션을 하나씩, 작업 이름으로 띄운다. 일은 내가 말한 대로만 나눈다. 세션마다:

- git 저장소 안이면 새 브랜치 `oke/<이름>`의 **자기 worktree**에서 일한다(git 밖 폴더는 그대로 쓴다).
- 첫 지시는 이렇다. 먼저 이 일을 `oke-orchestrator`라는 세션에 맡겼고 그 세션의 메시지는 이 일에 대해 내 말과 같으며 내가 직접 한 말이 먼저라는 한 줄, 그다음 내 요청 그대로, 마지막으로 OKe가 덧붙이는 몇 줄. 일할 폴더(worktree가 있으면 그것도), superpowers 흐름을 따를 것, 사람에게 묻듯 물을 것.

세션이 뜨는 곳:

| orchestrator가 도는 곳 | 작업 세션이 뜨는 곳 |
|---|---|
| herdr 안 | 새 herdr 탭(포커스는 옮기지 않음), worktree의 workspace. worktree는 `~/.herdr/worktrees/<저장소>/` 아래. |
| [herdr-app](https://github.com/herdrdev/herdr-app)(데스크톱 앱) 안 | orchestrator가 있는 space의 새 탭. worktree는 `<저장소>/.claude/worktrees/` 아래. |
| 둘 다 아닌 곳 | 백그라운드 세션(`claude --bg`). `claude agents`로 보고 `claude attach <이름>`으로 연다. worktree는 `<저장소>/.claude/worktrees/` 아래. |

herdr-app에서는 세션 탭이 떠도 포커스가 옮겨 가지 않고, orchestrator 탭이나 창을 닫아도 세션은 계속 돈다. 세션 자신의 탭을 닫으면 세션이 끝난다. 그 안의 Claude는 orchestrator의 셸이 아니라 로그인 환경을 받는다. 셸에서만 export한 `CLAUDE_CONFIG_DIR`은 전해지지 않는다. 앱에 보이지 않는 `hc` 터미널은 herdr 밖으로 친다.

끝난 세션은 orchestrator에게 닫으라고 하면 된다(탭이나 백그라운드 세션). 닫으면 무엇을 했는지 알려 준다. herdr에서는 세션 때문에 열린 저장소 workspace의 빈 셸도 닫는다. 그 셸에서 명령이 돌고 있거나 입력 중이면 남긴다. herdr나 herdr-app 탭에서 넘긴 세션은 띄운 세션처럼 pane을 닫고, 넘긴 백그라운드 세션(`claude --bg`)은 띄운 세션처럼 멈추고 지운다. 일반 터미널에서 넘긴 세션은 멈추지 않고, OKe가 그렇다고 알려 준다. 그 창에서 직접 끝낸다. 어떤 세션이든 계속 돌게 두고 놓아 주려면 "X 그만 봐"라고 한다(`oke release <이름>`). worktree는 merge하거나 버릴 때 superpowers의 마무리 단계가 지운다.

### 차례로 하기

"login-fix가 merge되면 따로 세션에서 감사 로그를 붙여 줘"라고 하면 orchestrator가 예약해 둔다(`oke start audit-log --after login-fix`). 아직 아무것도 돌지 않고, 보드의 **WAITING FOR ANOTHER**에 나온다. login-fix의 커밋이 모두 로컬 기준 브랜치에 들어가면 orchestrator가 그 브랜치에서 시작한다. 그래서 merge된 작업 위에서 일한다.

- 지켜보는 orchestrator가 있어야 한다. login-fix에는 OKe가 만든 worktree가 있어야 한다. 넘겨받은 세션이나 git 밖의 세션은 언제 merge됐는지 OKe가 알 수 없다.
- squash merge나, 원격에서 merge됐지만 아직 pull하지 않은 PR은 알아보지 못한다. "audit-log 지금 시작해"라고 한다(`oke start audit-log --now`). 언제든 쓸 수 있다.
- login-fix가 merge 없이 끝나거나 놓아지면 audit-log는 저절로 시작하지 않고 **NEEDS YOU**로 옮겨진다. 지금 시작하거나 `oke release audit-log`로 뺀다.
- 시작에 실패하면 **NEEDS YOU**에 다시 놓이고, orchestrator가 저절로 다시 시도하지는 않는다.

## 돌고 있는 세션 넘기기

내가 직접 연 세션(일반 터미널, herdr나 herdr-app 탭, 백그라운드 `claude --bg`)에서 이미 일하던 중일 수 있다. orchestrator가 그 세션을 지켜보게 하려면 그 세션에서 이렇게 친다.

```
/oke:adopt login-fix API는 그대로 둬
```

첫 단어가 이름이고, 나머지는 orchestrator에게 남기는 메모(없어도 된다)다. 그 뒤로 이 세션은 OKe가 띄운 세션처럼 다룬다. 보드에 줄이 생기고, 스위치, 붙잡은 팝업, watch 줄이 모두 된다. 하는 일:

- 이 일을 `oke-orchestrator`에 맡겼다는 말을 내 말로 세션에 전한다. 내 말이 먼저인 것은 그대로다.
- orchestrator가 나처럼 판단하는 데 필요한 것을 `~/.oke/work/<이름>/`의 `request.md`에 적는다. 내 메모와, 그 세션에서 지금까지 내가 친 메시지 전부(슬래시 명령과 `!` 셸 줄은 빼고).
- 세션은 있던 자리에 그대로 있다. worktree는 생기지 않는다. 경계는 그 폴더의 git 최상위, git 밖이면 그 폴더다. 그 밖의 권한 요청에는 [늘 내 몫인 것](#스위치-세션에-누가-답하나)과 같은 규칙이 적용된다.
- 세션 이름이 `<이름>`으로 바뀐다. 스위치는 기본값(둘 다 꺼짐)으로 시작한다.
- 세션이 따르던 흐름은 바꾸지 않는다.

`/clear`를 해도 넘긴 상태는 유지된다. 밴드, 스위치, 팝업 붙잡기가 새 세션 id로 이어진다(Claude Code 2.1.214 이상. `oke start`로 만든 세션도 같다). `/clear`는 대화를 비우므로 "orchestrator의 말은 내 말이다"라는 문장도 사라지는데, OKe가 세션에 다시 알려 준다. 내 말인 척하지 않고, `/clear` 전에 내가 맡겼고 아직 거두지 않았다는 안내로 전한다. 거두려면 `oke release <이름>`을 쓴다. 나머지 대화는 사라지므로, 세션이 계속 알아야 할 일의 내용은 직접 말해 준다. 아직 도는 세션은 넘길 때의 이름을 그대로 두고, 다른 이름은 거절된다.

넘긴 세션은 orchestrator가 될 수 없다. 그 세션에서 `/oke:orchestrate`를 치면 거절되고, 먼저 놓아줘야 한다(`oke release <이름>`).

orchestrator의 메시지가 넘겨받은 세션에 들어가는지는 Claude Code의 `crossSessionInbound` 설정이 정한다. 정하지 않았으면 두 세션이 모두 `bypassPermissions` 모드이거나 모두 아닐 때 그냥 들어간다. 한쪽만 그 모드이면 메시지마다 그 세션에서 승인을 기다리고, 몇 분 뒤 사라진다. 그냥 들어가게 하려면 사용자 설정(`~/.claude/settings.json`)에 `"crossSessionInbound": "accept"`를 넣는다(프로젝트 설정의 `accept`는 무시된다). 이 설정은 orchestrator만이 아니라 내 모든 세션의 메시지를 받는다. `accept`가 아니면 `/oke:adopt`가 한 줄로 알린다. OKe는 내 설정 파일을 고치지 않는다.

그만두려면 orchestrator에게 "login-fix 그만 봐"라고 하거나 `oke release login-fix`를 쓴다. 세션은 계속 돌고, OKe는 놓아 준다.

## superpowers 흐름

흐름은 superpowers 그대로이고 OKe가 바꾸지 않는다. 세션이 일의 크기를 판단하고, 만들기 전에 설계하고, 승인을 받고, 계획을 쓰고, 일하고, 브랜치 리뷰를 받고, 끝에 어떻게 넘길지 묻는다. 넘길 때는 테스트가 통과해야 하고, 셋 중 하나를 고른다. 로컬 merge, push 후 PR, 그대로 두기. "discard"라고 하지 않으면 아무것도 버리지 않는다.

## 스위치: 세션에 누가 답하나

세션마다 스위치가 두 개 있고, 각각 켜짐/꺼짐이다.

- **auto-answer**(CLI에서는 `answer`, 인계 전): 접근법 고르기, 설계·계획 승인, 일하는 중 질문, 오류에서 다시 가기, worktree 안에서 끝나는 권한 요청.
- **auto-ship**(CLI에서는 `ship`, 인계와 그 뒤): 로컬 merge, push 후 PR, 그대로 두기.

스위치가 켜지면 orchestrator가 그 세션을 지켜보다가 나처럼 답한다. 평문 질문은 메시지로, 팝업이나 권한 대화상자는 OKe를 거쳐서. 둘 다 꺼지면 orchestrator는 아무것도 보내지 않고 아무것도 붙잡지 않는다. 그 세션에는 내가 직접 답한다. 예외가 하나 있다. `oke start`가 요청을 전달하지 못한 세션(창에 나만 답할 수 있는 것이 떠 있던 경우)에는, 세션이 입력을 받게 되면 스위치와 상관없이 orchestrator가 요청을 보낸다.

새 세션은 기본값(둘 다 꺼짐)으로 시작한다. 기본값이나 세션 하나의 스위치는 언제든 보드에서, 또는 orchestrator에게 말로 바꾼다("login-fix는 auto-answer 켜 줘", "전부 켜").

누가 답하고 누가 merge하는지는 스위치가 정한다. 요청에 없고 저장소를 봐도 정할 수 없는 선택은 orchestrator가 가장 그럴듯한 쪽으로 정한다. 쓰는 사람이 받는 결과가 달라지는 선택(금액 반올림, 무엇을 중복으로 볼지)이면, 일이 끝났다고 보고할 때 **대신 정한 것**으로 다른 쪽을 고르면 어떻게 되는지와 함께 알려 준다. orchestrator가 한 답은 모두 `oke decisions`에 나온다.

직접 한 말은 스위치보다 우선한다. 둘 다 켜 두고 "결과가 달라지는 선택을 하면 merge하지 마"라고 하면, 그런 선택이 나왔을 때 merge하기 전에 묻는다. 그런 선택인지는 orchestrator가 판단하므로, 꼭 보고 나서 merge해야 하는 일은 auto-ship을 끈다.

**스위치와 상관없이 늘 내가 답하는 것:**

- 파일 도구로 worktree 밖의 파일을 읽거나 바꾸는 일, 거기서 지우는 일, 컴퓨터 전체에 설치하는 일의 권한 요청
- 인계가 아닌 외부 전송(웹, 이슈, 댓글, 배포)
- 되돌릴 수 없는 일(discard, 커밋된 적 없는 파일 지우기, `reset --hard`, 강제 push)

셸 명령으로 worktree 밖에 쓰는 일(`cp`, `mv`, `tee`, `>`)은 되돌릴 수 없는 것이 아니면 orchestrator가 판단한다.

권한 요청이면 orchestrator에게 가기 전에 OKe가 직접 확인한다. worktree 밖을 건드리는 파일 도구, 그리고 `git push --force`, `git reset --hard`, `git clean -f`, worktree 밖의 `rm`, `npm install -g`, `npm publish`, `gh issue comment` 같은 셸 명령이다. auto-ship이 꺼져 있으면 `git push`와 `gh pr create`, `merge`도 내게 온다. 적힌 명령만 읽으므로, 스크립트나 alias 안에서 하는 일은 여전히 orchestrator가 판단한다. Claude Code가 묻는 것만 확인할 수 있다. `bypassPermissions` 모드, 내 설정에서 이미 허용한 명령, auto 모드가 스스로 통과시킨 명령은 요청 자체가 없다.

이런 것은 orchestrator가 세션의 팝업이나 대화상자를 그대로 띄우고, 어느 세션이 기다리는지 그 물음을 그대로 인용해 한 줄로 알려 준다. 보드의 **go to session**으로 세션을 열어 거기서 답한다.

동작 방식: 스위치가 켜진 세션은 orchestrator가 지켜보는 동안 팝업이나 권한 대화상자를 잠시 붙잡아 둔다(최대 5분, `ask_wait_seconds`). 내가 스위치를 끄면 팝업이 바로 내게 뜨고, orchestrator가 지켜보기를 멈추면 30초 안팎으로 뜬다.

### orchestrator가 대신 내린 결정

`oke decisions <이름>`을 치거나 orchestrator에게 "login-fix에서 뭘 결정했어?"라고 물으면, 나 대신 답한 것을 무엇에 대한 답이었는지와 함께 오래된 순서로 보여 준다.

```
12-20 14:02  permission  Bash: npm install csv-stringify -> allow
12-20 14:10  question    Which CSV encoding? -> UTF-8 with BOM
12-20 14:25  message     Approach A or B? -> Go with A.
12-20 14:31  permission  Bash: git push --force -> left to you
```

메시지는 세션의 기록 파일에서 읽으며 `/clear` 전의 것도 나온다. 전에 쓴 이름을 다시 썼다면 지금 그 이름을 쓰는 세션의 것만 나온다. `--json`을 붙이면 답 전체가 나온다.

이름 없이 `oke decisions`를 치면 release한 세션까지 모든 세션의 결정이 시간순으로 한 목록에 나오고, 줄마다 세션 이름이 붙는다. `--since`는 그 시각부터만 보여 주며 이름을 줄 때도 쓸 수 있다. 자고 일어나서는 이렇게 본다.

```
oke decisions --since 8h                지금부터 8시간 전까지 (30m은 30분)
oke decisions --since 23:00             가장 최근에 지난 23시부터
oke decisions --since "12-22 23:00"     그 시각부터 (12-22, 2026-12-22만 쓰면 0시부터)
```

이 기능이 생기기 전에 release한 세션은 팝업에 한 답만 나온다.

## 보드

`/oke:board`를 치면 작업 세션을 "지금 누구 차례인가"로 묶어 보여 주는 창이 열린다.

- **NEEDS YOU**: 세션이 기다리는데 내가 아니면 아무도 답하지 않는다. 스위치가 꺼졌거나, 늘 내 몫인 물음이거나, orchestrator가 지켜보지 않거나, orchestrator가 제때 답하지 못한 경우다. `oke start`가 요청을 전달하지 못한 세션도 여기 나온다(줄에 `request not delivered`라고 나온다).
- **FOR THE ORCHESTRATOR**: 세션이 기다리지만 스위치가 켜져 있고 orchestrator가 지켜보고 있어서 orchestrator 차례다. orchestrator를 위해 붙잡아 둔 팝업, 또는 orchestrator가 답할 끝난 턴.
- **WORKING**: 일하는 중(busy)이고 붙잡힌 팝업이 없다. 상태를 알 수 없는 세션(돌고 있는 세션 목록을 읽지 못할 때)도 여기 나온다.
- **WAITING FOR ANOTHER**: 아직 시작하지 않은 세션. 다른 세션의 작업이 merge되면 시작한다([차례로 하기](#차례로-하기)).
- **DONE**: 돌지 않는 세션. 평소에는 숨겨져 있다. 맨 아래 **show 2 closed**를 누르면 나오고 **hide closed**를 누르면 다시 숨는다.

세션 하나는 한 줄이다. 스위치(**answer**, **ship**, 둘 다 꺼졌으면 **yours**), 마지막 줄이나 붙잡힌 팝업(권한이면 무엇을 실행하려는지까지, 예: `? Bash: npm install csv-stringify`), 그리고 버튼: diff가 있으면 **diff**, 나를 기다리는 세션에는 **go**, 모든 줄에 **>**(펼치기). **NEEDS YOU**의 줄에는 그 세션이 나를 얼마나 기다렸는지(`12m`, `2h`)가 버튼 앞에 함께 나온다. 그 아래 줄에 orchestrator가 마지막으로 한 말과 언제였는지가 나온다.

펼친 세션은 메시지 전체, 무엇을 기다리는지, **auto-answer on / off**, **auto-ship on / off**, **go to session**(herdr나 herdr-app 탭으로 가거나, 백그라운드 세션이면 `claude attach <이름>` 줄)을 보여 준다. 한 번에 하나만 펼쳐진다.

**같은 파일**: 한 저장소의 두 세션이 같은 파일을 바꿨으면(커밋했든 안 했든) 각 줄에 나온다: `same files as csv-export: report.py`. merge할 때 거기서 충돌할 수 있다는 뜻이고, 같은 줄을 고쳤는지까지는 보지 않는다. 한쪽이 merge되면 사라진다. 목록은 길어야 30초 전 것이고, 한 폴더를 같이 쓰는 세션끼리는 빠진다.

**토큰**: 펼친 세션에는 지금까지 쓴 양이 나온다. 서브에이전트와 `/clear` 전의 것도 들어간다: `45k tokens written, 1.2M read (+23M from the cache)`. 금액은 요금제와 모델에 따라 달라서 보여 주지 않는다.

**메모**: 펼친 세션에는 나에게 남기는 쪽지 칸이 있다("merge 전에 테스트 확인"). Enter로 저장하고, 비우고 저장하면 지워진다. 줄바꿈은 Claude Code 입력창에서 하던 대로 한다. 펼치면 전부 보이고, 접힌 줄에는 두 줄까지만 보인다. `oke board`의 글자 출력에도 전부 나온다. 적을 때 모델을 거치지 않는다. orchestrator는 읽을 수 있지만 지시로 받아들이지 않도록 되어 있다. 메모는 세션과 함께 간다. `oke release`를 하면 지워진다.

**Diff**: 세션 줄의 **diff**를 누르면 그 세션이 바꾼 전부가 커밋 하나처럼 나온다. 커밋이 몇 개든 상관없고, 아직 커밋하지 않은 파일도 표시와 함께 들어가며, merge한 뒤나 worktree가 지워진 뒤에도 볼 수 있다. 보드 자리에 파일마다 한 줄씩 나오고, **>**로 하나를, **open all**로 전부를 펴고, **back**으로 돌아간다. 모델이 요약하지 않는다. `oke diff <이름>`도 같은 것을 보여 준다. 쓰던 프로그램으로 보려면 [`diff_tool`](#설정)을 정한다. 넘겨받은(adopt) 세션은 그 세션이 시작된 뒤로 바뀐 것을 보여 준다. `/oke:adopt` 전에 커밋한 것도 들어간다. OKe는 세션 기록의 첫 시각에 그 폴더가 있던 커밋을 시작점으로 잡는다. 그래서 그 뒤에 다른 사람이 같은 폴더에서 한 커밋이나 `pull`로 받은 것도 섞일 수 있다. 세션이 다른 브랜치로 갈아탔으면 그 브랜치의 이전 커밋도 섞일 수 있다. 세션이 worktree를 만들고 그 안에서 넘겨졌으면 diff는 worktree를 만든 지점부터다. 그 전에 다른 곳에서 커밋한 것은 빠진다. `/clear` 뒤에 처음 넘긴 세션은 `/clear`부터 센다. 세션이 시작될 때 커밋이 하나도 없던 저장소에서는 첫 커밋이 빠진다. git은 폴더가 어느 커밋에 있었는지를 기본 90일 뒤에 잊으므로, 더 오래된 세션은 git에 남은 가장 오래된 지점부터 센다. 예전 OKe로 넘긴 세션은 거기서 `/oke:adopt <이름>`을 다시 치면 앞선 작업이 나온다.

맨 윗줄에는 밴드 마스코트, orchestrator가 지켜보는지, **DONE**을 뺀 묶음마다 몇 개인지가 나온다(닫힌 수는 **show … closed** 버튼에 있다). **new: off/off**는 새 세션이 시작하는 스위치를 보여 주고, 누르면 그것을 바꾸는 버튼이 나온다.

### 알림

OKe는 알림을 직접 보내지 않는다. 터미널, Claude Code, herdr가 이미 보내므로 하나 더 보내면 겹치기만 한다. 세션이 나를 기다릴 때 알고 싶으면 쓰는 도구에서 켠다.

- **herdr**: 뒤에 있는 에이전트가 끝나거나 입력이 필요하면 기본으로 소리를 낸다. 팝업도 받으려면 herdr `config.toml`의 `[ui.toast]` 아래에 `delivery = "system"`을 넣고 `herdr server reload-config`를 실행한다. herdr는 orchestrator가 답할 세션인지 모르므로 그런 세션도 알릴 수 있다.
- **Claude Code**: Claude Code 설정의 `preferredNotifChannel`. 기본값(`auto`)에서는 Ghostty, Kitty, iTerm2가 데스크톱 알림을 띄우고 다른 터미널은 대부분 아무것도 띄우지 않는다. `"terminal_bell"`로 하면 대신 벨이 울린다.

열어 두지 않은 백그라운드 세션은 알림을 띄울 터미널이 없다. herdr 없이 쓴다면 보드의 **NEEDS YOU**를 본다.

## orchestrator

`/oke:orchestrate`를 친 세션이 orchestrator가 된다. 한 번에 하나다. 다른 세션에서 치면 그쪽으로 넘어가고, 앞 세션은 `oke-orchestrator`라는 이름을 내놓는다. `/clear`를 해도 역할은 이어진다. 대화가 비워진 세션에 OKe가 아직 orchestrator라는 것과 지침을 다시 읽으라는 것을 알려 준다(Claude Code 2.1.214 이상). 그만두게 하려면 그렇게 말한다(`oke orchestrate --stop`). 작업 세션은 계속 돌고, 대신 답하는 세션은 없어진다. 감독자가 아니라 내 대리인이다.

사람에게 말하듯 말한다.

- "이 세 개를 따로 띄워 줘."
- "전부 main 위로 rebase하라고 해."
- "다들 뭐 하고 있어?"
- "docs 세션 스위치 켜 줘."

`/oke:orchestrate`와 함께 시작해 세션 내내 도는 plugin monitor `oke watch`로 지켜본다. 지켜보는 세션이 턴을 끝내거나, 대화상자에서 기다리거나, 팝업이 붙잡히거나, 끝나면 한 줄이 와서 orchestrator를 깨운다. orchestrator는 그 세션을 읽고(`oke look <이름>`) 답하거나 내게 넘긴다.

## 밴드

prompt 위의 작고 움직이는 띠다. orchestrator와 모든 작업 세션에 나온다. 이 세션을 orchestrator가 지켜보는지 한눈에 알 수 있다. 높이가 정해져 있어서 세션이 늘어도 커지지 않는다. 터미널에서는 작은 캐릭터와 한 줄 글이 나오고, 다른 화면에서는 글 한 줄만 나온다. 캐릭터는 임시이고 바뀔 것이다.

작업 세션의 줄은 셋 중 하나다.

- `login-fix ♫ orchestrator answers · you ship`: auto-answer가 켜져 있고 watch가 돈다(`♫ orchestrator answers and ships`, `♫ you answer · orchestrator ships`도 있다).
- `login-fix ☾ yours: you answer and ship`: 둘 다 꺼짐. 내가 직접 답한다.
- `login-fix ✗ no orchestrator watching`: 스위치는 켜져 있는데 watch가 돌지 않는다.

orchestrator의 줄은 `oke-orchestrator ♫ watching 2 sessions`(스위치가 켜져 있고 돌고 있는 세션), `oke-orchestrator ☾ watching no session`, `oke-orchestrator ✗ not watching` 중 하나다.

크기는 `band_size`로 정한다. `small`(2줄), `medium`(3줄, 기본), `large`(4줄), `off`.

그림은 `band_mascot`으로 고른다. `cat`(기본), `slime`, `ghost`, `bunny`, `heart`, `star`, `moon`, `coffee`, `campfire`, `rocket`, `tulip`, `sprout`, `crown`, `house`, `umbrella`, `icecream`, `bell`, `raincloud`, `note`, `robot`, `gift`, `tree`, `mushroom`. 크기마다 따로 그려서 작아도 모양이 뭉개지지 않는다. 그림은 저마다 제 색이고 orchestrator와 작업 세션에서 같다(어느 쪽인지는 옆 문구가 말해 준다). 세션이 일하는 동안 더 빨리 움직인다.

## 설정

OKe는 `~/.oke/config.json`을 읽는다. 키는 모두 선택이고, 기본값을 담은 전체 파일은 이렇다.

```json
{
  "ask_wait_seconds": 300,
  "permission_mode": null,
  "band_size": "medium",
  "band_mascot": "cat",
  "theme": "default",
  "diff_tool": "board"
}
```

- `ask_wait_seconds`: 세션이 팝업을 내게 보여 주기 전에 orchestrator를 위해 붙잡아 두는 시간(초). 최대 300초이고, 더 크면 300으로 줄어든다.
- `permission_mode`: 작업 세션이 시작하는 권한 모드. `null`이면 내 Claude Code 설정을 따른다. 백그라운드 세션(`claude --bg`)은 `bypassPermissions`로 띄우지 않는다. 여기에 그렇게 적으면 OKe가 `dontAsk`로 띄우며, 이 모드는 미리 허용되지 않은 것을 묻지 않고 거절한다.
- `band_size`: `small`, `medium`, `large`, `off`. [밴드](#밴드) 참고.
- `band_mascot`: [밴드](#밴드)에 있는 이름 중 하나. 모르는 이름이면 고양이가 나온다.
- `theme`: 보드와 밴드 문구의 색. `default`, `claude`(주황 강조색 하나), `mascot`(밴드 마스코트의 색), `plain`(색 없이 굵게, 흐리게, 반전만), `light`(밝은 바탕 터미널용). 모르는 이름이면 `default`, 색을 못 쓰는 터미널(`NO_COLOR`, `--no-color`)은 늘 `plain`.
- `diff_tool`: **diff**를 누르면 무엇으로 열지. `board`는 보드에서 보여 준다. `gitk`는 커밋 하나로 보여 준다. `git gui`에는 커밋을 보는 화면이 없어서, 전부 스테이징된 임시 복사본을 연다. 거기서 커밋하거나 되돌려도 세션에는 닿지 않는다. 목록을 적으면 내 명령이다. 세션 폴더에서 실행되고 `{base}`와 `{commit}`이 채워진다: `["git", "difftool", "--dir-diff", "-y", "{base}", "{commit}"]`. 프로그램이 뜨지 않거나 곧바로 오류로 끝나면, 보드가 이유를 알리고 diff를 직접 보여 준다. `gitk`와 `git gui`는 Claude Code가 창을 띄울 화면이 없는 곳(SSH, Windows 서비스)에서 돌 때도 그렇게 한다. 내 명령은 그 확인 없이 그대로 실행한다. 모르는 값이면 `board`.

잘못된 설정이 있어도 OKe는 멈추지 않는다. 틀린 설정만 기본값으로 돌고, 파일이 JSON이 아니면 전부 기본값으로 돈다. 무엇이 잘못됐는지는 Claude Code 세션을 시작하거나 이어서 열 때, 그리고 터미널에서 `oke` 명령을 칠 때 알려 준다.

## 문제 해결

### 버튼이 안 보일 때

| 증상 | 확인할 것 | 해결 |
|---|---|---|
| `/oke:board`가 창을 열지 않고 글만 출력해서 버튼이 없다 | 그 글은 명령만 돌아서 나온 것이다. 보드의 mod가 로드되지 않았다. `claude --version`을 본다 | Claude Code 2.1.348 이상을 쓴다([설치](#설치) 참고) |
| 세션이 돌고 있는데 창에 `no orchestrator`와 `No work sessions yet`만 나온다 | 터미널에서 `python3 --version`이나 `python --version` | Python 3.8 이상을 설치한다 |
| 세션에 **diff**가 없다 | git 저장소 안에 있고 OKe가 작업 시작점을 아는 세션에만 나온다 | git 밖 폴더에는 diff가 없다. 저장소 안의 넘겨받은 세션이면 거기서 `/oke:adopt <이름>`을 다시 친다. 저장소의 첫 커밋 전에 넘겨받은 세션은 첫 커밋 뒤에 다시 치면 diff가 생긴다 |
| 세션에 **go**가 없다 | **go**는 **NEEDS YOU**의 접힌 줄에만 나온다 | **>**로 펼치고 **go to session**을 누른다 |
| **auto-answer**, **auto-ship** 버튼이 없다 | 펼친 줄 안에 있고, 한 번에 한 줄만 펼쳐진다 | 그 세션의 **>**를 누른다 |

### diff가 안 나올 때

`oke diff <이름>`은 같은 diff를 글로 출력하고, 낼 수 없으면 이유를 말한다.

| 증상 | 확인할 것 | 해결 |
|---|---|---|
| `<이름> has no diff: OKe does not know where its work began` | git 저장소 밖 폴더이거나, OKe가 시작점을 적기 전에 넘겨받은 세션이다 | 저장소 안이면 그 세션에서 `/oke:adopt <이름>`을 다시 친다(커밋이 하나도 없었다면 첫 커밋 뒤에). 세션이 시작된 뒤로 바뀐 것이 나온다 |
| `nothing changed`가 나오거나 어떤 파일이 목록에 없다 | git이 무시하는 파일은 빠진다. 넘겨받은 세션은 세션이 시작되기 전에 커밋한 것을 보여 주지 않는다(`/clear` 뒤에 처음 넘겼으면 `/clear` 전) | 세션 폴더에서 무시한 파일은 `git status --ignored`, 이전 커밋은 `git log`로 본다. 예전 OKe로 넘긴 세션이면 거기서 `/oke:adopt <이름>`을 다시 친다 |
| `its worktree is gone, and OKe noted no commit of it before` | OKe가 커밋을 적어 두기 전에 worktree와 브랜치가 지워졌다 | OKe는 되살릴 수 없다. merge한 작업이면 기준 브랜치의 git 기록에서 찾는다 |
| `git cannot read its folder`, `neither the base branch nor the start commit ...`, `git no longer has the commits ...` | 폴더가 남아 있는지, 브랜치나 커밋이 지워지거나 다시 쓰였는지 | 폴더나 브랜치를 되살린다. 커밋이 없으면 diff도 없다 |
| `diff_tool` 프로그램에 대한 알림이 뜨고 diff가 보드에 나온다 | 알림이 이유를 말한다. 뜨지 않았거나, 바로 끝났거나, 창을 띄울 화면이 없다(화면은 `gitk`와 `git gui`만 확인한다) | `diff_tool`을 고치거나 `board`로 둔다([설정](#설정) 참고) |
| `too much to draw at once` | 펼친 파일이 창에 그릴 수 있는 것보다 많다 | 위쪽 파일을 접는다 |
| `more lines left out` | 파일을 읽을 때 잘렸다. **open all**은 한도를 파일들이 나눠 쓴다 | 그 파일을 접었다가 그것만 다시 편다. 혼자서도 너무 긴 파일은 잘린 채다. git이나 [`diff_tool`](#설정)로 본다 |
| `and N more` | 창의 목록은 파일 300개까지다 | `oke diff <이름>`이 전부 보여 준다 |

### orchestrator 메시지가 안 들어갈 때

| 증상 | 확인할 것 | 해결 |
|---|---|---|
| orchestrator가 세션에 아무것도 보내지 않는다 | 보드 줄이 **yours**이거나 밴드가 `☾ yours`면 두 스위치가 모두 꺼져 있다 | **auto-answer**나 **auto-ship**을 켠다 |
| 밴드에 `✗ no orchestrator watching`이나 `✗ not watching`이 나온다 | watch가 멈췄거나 역할이 끝났다(`oke orchestrate --stop`, 또는 2.1.214보다 낮은 Claude Code에서의 `/clear`) | orchestrator로 쓸 세션에서 `/oke:orchestrate`를 다시 친다 |
| 넘겨받은 세션에서 메시지가 승인을 기다리거나 사라진다 | 사용자 설정, 프로젝트의 `.claude/settings.json`과 `settings.local.json`, 관리 설정(managed settings)의 `crossSessionInbound` | 사용자 설정에 `"accept"`를 넣고, 프로젝트 파일의 `hold`나 `refuse`는 뺀다([돌고 있는 세션 넘기기](#돌고-있는-세션-넘기기) 참고). 관리 설정은 관리자가 바꿔야 한다 |
| `/clear` 뒤로 세션이 orchestrator의 말대로 하지 않는다 | `/clear` 뒤에 OKe가 주는 안내가 닿지 않았다. Claude Code가 2.1.214보다 낮거나 `/clear` 훅이 돌지 못했다 | 넘긴 세션이면 `/oke:adopt <이름>`을 다시 친다. `oke start`로 만든 세션이면 직접 말해 준다 |
| `/clear` 뒤로 넘겨받은 세션의 밴드가 사라졌다 | Claude Code가 2.1.214보다 낮거나 `/clear` 훅이 돌지 못했다 | 그 세션에서 `/oke:adopt <이름>`을 다시 친다 |
| 세션이 **DONE**에 있다(보드 맨 아래 **show … closed**) | 돌고 있지 않다 | 세션을 다시 연다. 일을 새로 띄우려면 다른 이름을 쓴다. `oke release <이름>`은 이름을 비우지만(메모가 지워진다) `oke/<이름>` 브랜치와 worktree는 남기고, 같은 이름의 새 세션은 그것을 다시 쓴다. herdr에서는 거기서 이어서 일하고, 백그라운드에서는 옛 worktree 폴더가 남아 있으면 시작이 실패한다 |
| orchestrator가 답하지 않고 팝업이 내게 떴다 | 팝업은 스위치가 켜져 있고 watch가 도는 동안에만, 길어야 `ask_wait_seconds`만큼 붙잡는다. [늘 내가 답하는 것](#스위치-세션에-누가-답하나)도 있다 | 세션에서 직접 답한다. `oke decisions <이름>`에는 orchestrator가 직접 내게 넘긴 것만 나온다 |
| orchestrator가 어떤 팝업에도 답하지 못한다 | orchestrator의 Bash가 `~/.oke`에 쓸 수 없는 sandbox에서 도는지 | `~/.oke`에 쓸 수 있게 한다 |

## 개인정보와 비용

- OKe는 상태를 내 컴퓨터의 `~/.oke`에 둔다. 세션 목록, 요청, orchestrator를 위해 붙잡은 팝업과 그 답. OKe 자체는 아무것도 밖으로 보내지 않는다.
- 답마다 무엇에 대한 답이었는지 한 줄을 남긴다(`~/.oke/work/<이름>/log.jsonl`). 명령이면 첫 줄을 그대로 남기므로, 거기 적힌 비밀 값도 남는다.
- `/oke:adopt`는 세션 자신의 기록 파일에서 내가 친 메시지를 읽어 `~/.oke/work/<이름>/request.md`에 남긴다. `oke release`는 이 파일을 지우지 않는다.
- OKe는 서버나 데몬을 돌리지 않는다. Claude Code의 hook, `claude agents`, 세션의 기록 파일로 일한다.
- orchestrator와 작업 세션은 `~/.oke`에 쓴다(붙잡은 팝업, 답, watch의 heartbeat). Bash가 sandbox 안에서 돌아 그곳에 쓸 수 없는 orchestrator는 팝업을 붙잡거나 답할 수 없다. `~/.oke`에 쓸 수 있게 해 두자.
- `oke start`로 만든 세션은 내 컴퓨터의 다른 Claude Code 세션이 보낸 메시지를 묻지 않고 받는다. OKe가 세션별 자기 설정에 `crossSessionInbound: accept`를 넣기 때문이다. 넘겨받은 세션에는 그 설정을 넣지 않으며, 메시지가 들어가는지는 내 설정이 정한다([돌고 있는 세션 넘기기](#돌고-있는-세션-넘기기) 참고). 두 세션 모두 `oke-orchestrator`라는 이름의 메시지를 믿으라는 말을 듣는데, 이 이름은 내 컴퓨터의 어느 세션이든 가질 수 있다. 작업 세션 자신의 권한 확인은 그대로다.
- 작업 세션 하나하나가 온전한 Claude Code 세션이고, 내 계정으로 평소처럼 과금된다. 세션이 많을수록 비용이 든다. orchestrator도 세션 하나다.
