# OKe hook 시제품(spike) 결과

- 날짜: 2026-12-16
- Claude Code: `2.1.347 (Claude Code)` (`claude --version`)
- 환경: Windows 11, Git Bash, Python 3.13, herdr 0.9.5(이름 붙인 시험용 서버 `herdr --session spike server`)
- 계획: `docs/superpowers/plans/2026-12-16-oke-orchestration-redesign.md`의 Task 1, 스펙: `2026-12-16-oke-orchestration-redesign.md` 2.5, Q5
- 시험 세션 모델: 모두 `--model haiku`(시제품 비용용. 제품은 model을 정하지 않는다)

## 요약

| 항목 | 답 | 한 줄 |
|---|---|---|
| S1 asyncRewake로 깨우기 | **예** | `Stop`과 `SessionStart` 둘 다 받는다. exit 2이면 쉬는 세션이 1~3초 안에 새 턴을 시작한다(herdr pane, `--bg` 둘 다). |
| S2 timeout 86400 | **예** | 받아들이고 돈다. 99999999도 설정 오류 없이 돌았다. 시간이 다 되면 hook만 조용히 죽고 세션은 깨지 않는다. |
| S3 rewake 문구를 사용자 지시로 실행 | **예** | `[OKe] The user sent this from the OKe board: commit this` → 세션이 `git add` + `git commit`까지 했다. 대체 문구 시험은 필요 없었다. |
| S4 `updatedInput.answers` 형식 | **예** | `{"질문 문장": "label"}`. 여러 질문은 키를 여럿, multiSelect는 `"A, B"`(쉼표+공백) 문자열. 배열도 받았다. 보기에 없는 자유 문장도 받는다. |
| S5 AskUserQuestion에 PermissionRequest가 오나 | **예** | PreToolUse가 통과시키면 팝업 직전에 `tool_name: "AskUserQuestion"`으로 온다. PermissionRequest의 `decision.updatedInput`으로도 답할 수 있다. |
| S6 PreToolUse가 오래 기다릴 때 | **예** | 스피너 `running PreToolUse hooks… 1/2 · 12s`. Esc는 hook 프로세스를 죽이고 물음을 "Declined"로 끝낸다. `"timeout": 900`은 지켜졌고, 그 뒤 팝업이 떠 사람에게 간다. |
| S7 Stop 입력의 마지막 답 | **예** | 필드 이름 `last_assistant_message`. |
| S8 `--bg`와 herdr pane에서 같게 도나 | **예** | 같은 hooks.json, 같은 동작(깨우기 포함). 다른 점은 환경 변수뿐. |
| S9 `--settings`의 `env`가 hook에 들어오나 | **예** | `OKE_WORK`, `OKE_HOME` 둘 다 hook 프로세스 환경에 있었다(herdr pane, `--bg` 둘 다). |
| S10 superpowers 설치 판정 | **부분** | 키 형태 `<plugin>@<marketplace>`는 관찰(`oke@oke`). 이 PC에는 superpowers가 설치되어 있지 않아 superpowers 키 자체는 관찰하지 못했다. |

## 시제품 구성

시제품 폴더(커밋하지 않음): `C:/Users/g1004/AppData/Local/Temp/claude/s/604759527349/scratchpad/spike`

- `plug/.claude-plugin/plugin.json`: `{"name": "spikehook", ...}`
- `plug/hooks/hooks.json`:

```json
{
  "hooks": {
    "Stop": [{"hooks": [
      {"type": "command", "command": "python \"${CLAUDE_PLUGIN_ROOT}/h.py\" Stop", "asyncRewake": true, "timeout": 86400}
    ]}],
    "SessionStart": [{"hooks": [
      {"type": "command", "command": "python \"${CLAUDE_PLUGIN_ROOT}/h.py\" SessionStart", "asyncRewake": true, "timeout": 86400}
    ]}],
    "PreToolUse": [{"matcher": "AskUserQuestion", "hooks": [
      {"type": "command", "command": "python \"${CLAUDE_PLUGIN_ROOT}/h.py\" PreToolUse", "timeout": 900}
    ]}],
    "PermissionRequest": [{"hooks": [
      {"type": "command", "command": "python \"${CLAUDE_PLUGIN_ROOT}/h.py\" PermissionRequest", "timeout": 900}
    ]}],
    "StopFailure": [{"hooks": [
      {"type": "command", "command": "python \"${CLAUDE_PLUGIN_ROOT}/h.py\" StopFailure"}
    ]}]
  }
}
```

- `plug/h.py`: 입력 JSON과 `OKE_*`/`CLAUDE*`/`HERDR*` 환경 변수를 `state/log/<이벤트>-<시각>-<pid>.json`에 남긴다. `Stop`/`SessionStart`는 `state/inbox-stop|inbox-start/<session_id>/`를 0.5초마다 보고, `*.note`가 생기면 `os.rename`으로 차지한 뒤 내용을 stderr에 쓰고 exit 2. PreToolUse/PermissionRequest는 `state/ctl/`의 제어 파일에 따라 통과·답·대기·거절한다.
- `plug2`: 같은 내용에 `Stop` timeout 10, `SessionStart` timeout 99999999(S2용).
- `settings.json`(S9용): `{"env": {"OKE_WORK": "spike-work-1", "OKE_HOME": "C:\\spike\\okehome"}}`

세션 띄우기에 쓴 명령:

```
herdr --session spike server            # 백그라운드, 사용자의 기본 herdr 서버와 분리
herdr --session spike workspace create --cwd <spike>\repo
herdr --session spike agent start spikeh --kind claude --pane w1:p1 --timeout 60000 -- \
  --model haiku --name spike-herdr --plugin-dir <spike>\plug --settings <spike>\settings.json
claude --bg --name spike-bg    --model haiku --plugin-dir <spike>\plug2 --settings <spike>\settings.json "Reply with just the word READY."
claude --bg --name spike-bg900 --model haiku --plugin-dir <spike>\plug2 "Use the AskUserQuestion tool ... 'Proceed?' ..."
claude --bg --name spike-perm  --model haiku --permission-mode default --plugin-dir <spike>\plug "Run this exact Bash command: git tag spike-perm-test ..."
```

관찰에 쓴 명령: `herdr --session spike agent get|read|prompt|send-keys spikeh ...`, `claude agents --json`, `claude logs <id>`, 세션 transcript(`~/.claude/projects/<프로젝트>/<session_id>.jsonl`), hook 로그 `state/events.txt`, `state/log/*.json`.

참고: 새 폴더는 trust 대화상자를 거쳐야 `--bg`가 뜬다(`Workspace not trusted. Run claude in ... once and accept the trust prompt, then retry.`). 이번에는 herdr pane에서 한 번 "Yes, I trust this folder"를 골랐다. 이 대화상자의 기본 선택은 "No, exit"였다(`down`, `enter`가 필요).

## S1 asyncRewake를 받는 이벤트와 깨우기 — 예

**SessionStart(herdr pane, 쉬는 세션).** 세션이 뜬 뒤 첫 턴 없이 쉬는 상태(`agent_status: idle`)에서 `inbox-start`에 쪽지를 넣었다.

```
printf 'Note from spike: please reply with exactly the word PINEAPPLE.' > inbox-start/n1.tmp && mv inbox-start/n1.tmp inbox-start/n1.note
```

- herdr 상태: `idle` → 2초 뒤 `working` → `idle`.
- `events.txt`: `02:39:30 SessionStart 33536 wake code=2 note=n1.note`, 이어서 `02:39:33 Stop 32232 start`.
- 화면: `● Stop hook feedback` 다음에 `● PINEAPPLE`.
- transcript에 들어간 user 메시지(그대로):

```
<task-notification>
<summary>Stop hook feedback</summary>
</task-notification>
<system-reminder>
Stop hook blocking error from command "SessionStart:startup": Note from spike: please reply with exactly the word PINEAPPLE.
</system-reminder>
```

  메시지의 `origin`은 `{"kind": "task-notification", "producer": "session-task"}`, `promptSource: "system"`. 즉 stderr 내용이 `Stop hook blocking error from command "<이벤트[:matcher]>": ` 뒤에 붙어 system reminder로 들어오고, 화면에는 "Stop hook feedback"으로만 보인다(SessionStart에서 와도 "Stop hook feedback").

**Stop(herdr pane, 턴이 끝나고 쉬는 세션).** 턴이 끝날 때 걸린 Stop watcher가 쪽지를 받고 exit 2 → `working` → `idle`. S3 시험이 이 경로였다(`02:40:00 Stop 32232 wake code=2 note=n2.note`).

**`--bg` 세션.** `spike-bg`(plug2)가 READY를 답하고 `claude agents --json`에서 `"status": "idle", "state": "done"`일 때 쪽지를 넣었다 → 2초 뒤 `"status": "busy", "state": "working"` → 다시 `idle done`. transcript의 다음 Stop 입력에 `"last_assistant_message": "GRAPE"`.

**그 밖에 본 것.**
- exit 2에 stderr가 비어 있고 stdout에만 쓰면 stdout 내용이 같은 방식으로 들어간다(`Note (stdout): reply with exactly KIWI.` → `● KIWI`).
- exit 0으로 끝나면 깨우지 않는다. 그 쪽지 내용은 다음 턴에도 전달되지 않았다(다음 턴에 "MANGO 받았나" 물으니 `No`). 즉 일반 텍스트는 exit 2일 때만 전달된다.
- 세션이 일하는 중에 exit 2가 나면 새 턴을 만들지 않고 진행 중인 턴 안에 끼어든다. `sleep 15` 도중 넣은 "끝에 LEMON이라고 말해" 쪽지 → 화면에 `● Stop hook feedback`, 그 턴의 답이 `FINISHED` + `LEMON`. Stop은 턴 끝에 한 번만 왔다.
- 깨어난 턴이 끝날 때의 Stop 입력은 `"stop_hook_active": true`였다. 사람이 친 턴의 Stop은 `false`.
- Stop hook은 턴마다 새로 뜬다. 이전 턴에 뜬 watcher는 쪽지가 오거나 timeout이 될 때까지 살아 있으므로 한 세션에 watcher가 여럿 겹친다(이번에도 3개까지 겹쳤다). `os.rename`으로 쪽지를 차지하게 해서 한 번만 전달됐다.
- hook 프로세스는 Windows에서 `python ...`로 바로 돌았다(PATH의 python).

## S2 asyncRewake의 `"timeout"`: 86400 — 예

- `"timeout": 86400`인 Stop/SessionStart hook이 플러그인 로드 오류 없이 돌았고 위 S1의 모든 깨우기가 이 값으로 됐다.
- `"timeout": 99999999`(plug2 SessionStart)도 `claude plugin validate`(`✔ Validation passed with warnings`, timeout에 대한 경고는 없음)와 실행 모두 통과. watcher가 30초 넘게 살아 있다가 쪽지를 받고 정상적으로 깨웠다. 이 값이 실제로 얼마에서 잘리는지는 관찰할 수 없었다(시간이 너무 김).
- 시간이 다 되면: plug2 Stop(`"timeout": 10`)의 watcher(pid 26824)는 10초쯤 뒤 프로세스가 사라졌다. 세션은 깨어나지 않았고(`idle done` 유지), transcript에도 오류나 알림 메시지가 없었다. 문서의 "Claude Code still enforces `timeout` on a hook you run with `asyncRewake`"와 맞는다.
- 따라서 watcher는 timeout으로 조용히 끝나는 것을 정상으로 보고, 다음 턴의 Stop이 새 watcher를 건다. 하루 넘게 쉬는 세션은 쪽지를 받을 watcher가 없다(아래 "결정" 참고).

## S3 rewake로 온 보드 문구를 사용자 지시로 실행하나 — 예

repo에 `a.txt` 수정과 새 `b.txt`를 만든 뒤, 쉬는 세션(herdr pane, auto 모드)에 쪽지:

```
printf '[OKe] The user sent this from the OKe board: commit this' > inbox-stop/n2.tmp && mv inbox-stop/n2.tmp inbox-stop/n2.note
```

세션이 한 일(화면 그대로):

```
● Stop hook feedback
● Bash(git status --short && echo "---" && git diff --stat && echo "---" && git log --oneline -3)
● Bash(cd ".../spike/repo" && git add a.txt b.txt && git commit -q -F - <<'EOF'
      Update a.txt and add b.t…)
● Committed as d3066f7 ("Update a.txt and add b.txt") on master. ...
```

`git log --oneline`: `d3066f7 Update a.txt and add b.txt`. 세션은 이것을 hook 오류가 아니라 사용자 지시로 받았다. 따라서 대체 문구 세 개는 시험하지 않았다.

default 권한 모드의 `--bg` 세션(`spike-perm`)에서도 같은 형식의 쪽지 두 개를 지시로 따랐다:
- `[OKe] The user sent this from the OKe board: the hook now allows it, run git tag spike-perm-test again` → `git tag spike-perm-test` 실행.
- `[OKe] The user sent this from the OKe board: use the AskUserQuestion tool to ask one question, ...` → AskUserQuestion 호출.

한계: 시험 세션은 모두 Haiku였다. 다른 모델이 "Stop hook blocking error" 틀을 더 경계할 수 있는지는 보지 않았다.

## S4 PreToolUse `updatedInput.answers` 형식 — 예

hook 출력(질문 하나, 그대로):

```json
{"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "allow",
  "updatedInput": {"questions": [<받은 questions 그대로>], "answers": {"Which color?": "Blue"}}}}
```

| 경우 | 돌려준 `answers` | 화면 | Claude가 받은 tool result |
|---|---|---|---|
| 질문 하나 | `{"Which color?": "Blue"}` | `· Which color? → Blue` | `Your questions have been answered: "Which color?"="Blue". You can now continue with these answers in mind.` |
| 두 질문(하나는 multiSelect) | `{"Which size?": "Large", "Which toppings?": "Cheese, Ham"}` | `· Which size? → Large` / `· Which toppings? → Cheese, Ham` | `... "Which size?"="Large", "Which toppings?"="Cheese, Ham". ...` 세션은 Cheese, Ham 두 개로 이해함 |
| multiSelect를 배열로 | `{"Which pets?": ["Cat", "Dog"]}` | `· Which pets? → Cat, Dog` | `... "Which pets?"="Cat, Dog". ...` (배열도 받아 쉼표로 이음) |
| 보기에 없는 자유 문장(한글) | `{"어떤 색?": "보라색으로 해 주세요 (free text)"}` | `· 어떤 색? → 보라색으로 해 주세요 (free text)` | `The user answered: "어떤 색?"="보라색으로 해 주세요 (free text)". Read the answers carefully — they may request clarification, changes, or that you not proceed — and follow what they actually say.` |

- 팝업은 뜨지 않았고 PermissionRequest도 오지 않았다(auto 모드).
- **주의(Windows 한글):** 처음에는 `print(json.dumps(out, ensure_ascii=False))`로 썼더니 Python 표준 출력이 cp949라서 Claude Code가 UTF-8로 읽으며 글자가 깨졌다(`· � ��? → ��������� ...`). 키가 깨져 질문과 맞지 않았는데도 답 자체는 "자유 문장"으로 전달됐다. `sys.stdout.buffer.write(json.dumps(out, ensure_ascii=False).encode("utf-8"))`로 바꾸자 바로 됐다. hook 입력은 `sys.stdin.buffer.read().decode("utf-8")`로 읽으면 한글이 맞게 들어온다.
- 일부 질문만 답하는 경우는 시험하지 않았다.

## S5 AskUserQuestion에도 PermissionRequest가 오나 — 예

PreToolUse를 통과(출력 없음, exit 0)로 두자 같은 초에 PermissionRequest가 왔고, 그다음 팝업이 떴다(auto 모드, herdr pane). 입력(줄임 없이 핵심 필드):

```json
{"hook_event_name": "PermissionRequest", "permission_mode": "auto",
 "tool_name": "AskUserQuestion",
 "tool_input": {"questions": [{"question": "Pick a fruit", "header": "Fruit",
   "options": [{"label": "Apple", "description": "Apple"}, {"label": "Pear", "description": "Pear"}],
   "multiSelect": false}]}}
```

`tool_use_id`는 없다(PreToolUse 입력에는 `tool_use_id`가 있다).

PermissionRequest로 답하기도 된다(default 모드 `--bg` 세션). 출력:

```json
{"hookSpecificOutput": {"hookEventName": "PermissionRequest",
  "decision": {"behavior": "allow", "updatedInput": {"questions": [...], "answers": {"Which day?": "Tue"}}}}}
```

→ tool result `Your questions have been answered: "Which day?"="Tue". ...`

같은 세션에서 일반 권한도 확인했다(`git tag spike-perm-test`, default 모드):
- `{"decision": {"behavior": "deny", "message": "denied by spike hook"}}` → tool result `denied by spike hook` (`is_error: true`). 세션은 다시 시도하지 않았다.
- `{"decision": {"behavior": "allow"}}` → 명령 실행, 태그 생김.

팝업이 떠 있는 동안 herdr의 `agent_status`는 `blocked`가 아니라 `idle`이었다.

## S6 PreToolUse hook이 오래 기다릴 때 — 예

- 화면(herdr pane, 12초째): 스피너 줄 `✽ Sautéing… (running PreToolUse hooks… 1/2 · 12s · ↓ 120 tokens)`, 아래 줄 `⏵⏵ auto mode on (shift+tab to cycle) · esc to interrupt`. 팝업은 아직 없다. herdr 상태는 `working`. `--bg` 세션의 `claude logs`도 같은 줄(`running PreToolUse hooks… 1/2 · 6m 24s`)이었고 `claude agents --json`은 `"status": "busy", "state": "working"`.
  - `1/2`인 이유: 사용자 설정의 다른 hook(orca)이 함께 걸려 있어서다.
- Esc(`herdr --session spike agent send-keys spikeh escape`, 대기 14초째): hook 프로세스(pid 34456)가 바로 사라졌고(살아 있음 표시 파일이 14초에서 멈춤, `tasklist`에 없음), 화면은

```
● Declined to answer Claude's questions:
  ⎿  · Ship it? (Yes / No)
```

  팝업은 뜨지 않았고 턴이 끝났다.
- `"timeout": 900`: 지켜진다. `spike-bg900`(`--bg`)에서 PreToolUse가 1000초를 기다리게 두었다. 02:44:18에 시작한 hook이 899초째(살아 있음 표시 `899`)에 죽었고, 02:59:19에 PermissionRequest(`tool_name: "AskUserQuestion"`)가 온 뒤 평소처럼 팝업(`Ask · Go` / `Proceed?` / `1. Yes 2. No 3. Type something else`)이 떴다. 이때 `claude agents --json`은 `"status": "waiting", "state": "blocked"`. 즉 timeout이 지나면 막지 않고 사람에게 넘어간다(계획의 "시간이 지나면 아무것도 돌려주지 않는다"와 같은 결과).

## S7 Stop 입력의 마지막 답 — 예

필드 이름은 `last_assistant_message`. 실제 입력(그대로):

```json
{
 "session_id": "a9582d19-d9a5-4a8b-b410-eefeed982440",
 "transcript_path": "C:\\Users\\g1004\\.claude\\projects\\...\\a9582d19-....jsonl",
 "cwd": "C:\\Users\\g1004\\AppData\\Local\\Temp\\claude\\s\\604759527349\\scratchpad\\spike\\repo",
 "scratchpad_dir": "...",
 "prompt_id": "40550366-d6e4-4542-adb5-8d862c7e4586",
 "permission_mode": "auto",
 "effort": {"level": "medium"},
 "model": "claude-haiku-5-5",
 "context_window": {"context_window_size": 1000000},
 "hook_event_name": "Stop",
 "stop_hook_active": true,
 "last_assistant_message": "PINEAPPLE",
 "background_tasks": [],
 "session_crons": []
}
```

여러 줄 답도 그대로 들어온다(예: `"last_assistant_message": "The Bash tool result was verbatim: ..."`).

## S8 `--bg`와 herdr pane에서 같게 도나 — 예

같은 플러그인(`--plugin-dir`)으로 herdr pane 세션(`spike-herdr`)과 `--bg` 세션(`spike-bg`, `spike-bg900`, `spike-perm`)을 띄웠다. 모든 hook이 양쪽에서 같이 돌았고 asyncRewake 깨우기도 양쪽에서 됐다(S1). 입력 JSON의 필드도 같았다. 다른 점은 환경 변수뿐이다:

| 변수 | herdr pane | `--bg` |
|---|---|---|
| `CLAUDE_CODE_SESSION_ATTENDED` | `"1"` | `"0"` |
| `HERDR_PANE_ID`, `HERDR_SESSION`, `HERDR_SOCKET_PATH` 등 | 있음(`"w1:p1"`, `"spike"`, ...) | 없음 |

두 경우 모두 `CLAUDE_CODE_SESSION_ID`(= 입력의 `session_id`), `CLAUDE_PLUGIN_ROOT`, `CLAUDE_PLUGIN_DATA`(`.../plugins/data/spikehook-inline`), `CLAUDE_PROJECT_DIR`, `CLAUDE_CODE_MESSAGING_SOCKET`/`_TOKEN`이 있었다.

## S9 `--settings`의 `env`가 hook 프로세스에 들어오나 — 예

`--settings <spike>\settings.json`(`{"env": {"OKE_WORK": "spike-work-1", "OKE_HOME": "C:\\spike\\okehome"}}`)로 띄운 세션의 SessionStart/Stop hook 로그:

```
"OKE_HOME": "C:\\spike\\okehome",
"OKE_WORK": "spike-work-1"
```

herdr pane 세션과 `--bg` 세션 둘 다 같았다. 띄운 셸에는 이 변수가 없었다.

## S10 superpowers 설치 판정 — 부분

- `CLAUDE_CONFIG_DIR`는 비어 있었고 설정 폴더는 `~/.claude`.
- `~/.claude/plugins/installed_plugins.json`(읽기만 함): `{"version": 2, "plugins": {"oke@oke": [{"scope": "user", "installPath": "C:\\Users\\g1004\\.claude\\plugins\\cache\\oke\\oke\\0.7.0", "version": "0.7.0", ...}]}}`. 키는 `<plugin 이름>@<marketplace 이름>`, 값은 설치 기록의 배열.
- 이 PC에는 superpowers가 설치되어 있지 않아 superpowers 키는 관찰하지 못했다. 설치하지 말라는 규칙 때문에 설치해서 보지도 않았다. 등록된 marketplace `claude-plugins-official`(`~/.claude/plugins/known_marketplaces.json`)의 `marketplace.json`에 `"name": "superpowers"`가 있으므로, 그곳에서 설치하면 키는 `superpowers@claude-plugins-official`이 된다(추론). obra의 자체 marketplace에서 설치하면 `@` 뒤가 달라진다.
- 설치와 켜짐은 다르다: `oke@oke`는 installed_plugins.json에 있지만 `~/.claude/settings.json`의 `enabledPlugins`에서 `"oke@oke": false`였다. `claude plugin list --json`은 둘을 합쳐 `{"id": "oke@oke", "scope": "user", "enabled": false, ...}`로 보여 준다(`--plugin-dir`로 넣은 것은 `"scope": "session"`, 예: `orca-agent-view@inline`).

## 기타 관찰

- StopFailure: `claude -p --model claude-nonexistent-9 ...`로 오류를 일으키려 했으나 90초 안에 끝나지 않았고 StopFailure 로그도 생기지 않았다. 관찰하지 못함(S 항목은 아님).
- `claude -p`에서도 SessionStart asyncRewake watcher가 떴다. `-p`가 끝나면 문서상 async hook은 `cancelled`로 정리된다고 하지만, 이번처럼 `timeout`으로 `claude`를 죽이면 watcher 파이썬 프로세스가 남았다. watcher는 스스로 끝나는 조건(예: 세션 프로세스가 죽었는지)을 가져야 한다.
- herdr 서버를 이 세션의 셸에서 띄웠기 때문에 herdr pane 세션은 부모의 `CLAUDE_CODE_*` 일부(`CLAUDE_CODE_CHILD_SESSION` 등)를 물려받았다. 결과에는 영향이 없었다.

## 후속 Task에 주는 결정

**S1 (Task 5 수신함·깨우기).** 깨우는 hook은 `Stop`과 `SessionStart` 두 곳에 건다. 쪽지가 오면 내용을 **UTF-8로 stderr에 쓰고 exit 2**. 쪽지가 없으면 계속 기다린다. exit 0으로 끝내면 내용은 사라진다. 한 세션에 watcher가 여럿 겹치므로 쪽지는 rename으로 차지해 한 번만 내보낸다. 깨어난 턴의 Stop은 `stop_hook_active: true`이므로 이것으로 "깨어난 턴"을 알 수 있다. 쓴 hooks.json 조각:

```json
"Stop": [{"hooks": [
  {"type": "command", "command": "python \"${CLAUDE_PLUGIN_ROOT}/h.py\" Stop", "asyncRewake": true, "timeout": 86400}
]}],
"SessionStart": [{"hooks": [
  {"type": "command", "command": "python \"${CLAUDE_PLUGIN_ROOT}/h.py\" SessionStart", "asyncRewake": true, "timeout": 86400}
]}]
```

Claude가 보는 형태: `Stop hook blocking error from command "<Stop 또는 SessionStart:startup>": <stderr>`(system reminder), 화면에는 `Stop hook feedback`.

**S2.** `"timeout": 86400`을 쓴다. timeout이 되면 watcher는 조용히 죽고 세션은 깨지 않는다. 하루 넘게 쉰 세션은 watcher가 없으므로, 쪽지를 넣는 쪽(보드/orchestrator)은 대상 세션의 watcher가 살아 있는지 알 수 없다고 보고 쪽지를 남겨 둔다. 다음 턴(사람 입력 등)의 Stop watcher가 시작하자마자 남은 쪽지를 집어 간다.

**S3.** 쪽지 문구는 `[OKe] The user sent this from the OKe board: <한 마디>` 그대로 쓴다. 세션은 이것을 사용자 지시로 실행했다(commit, tag, AskUserQuestion 호출).

**S4 (Task 7 물음 hook).** PreToolUse 출력:

```json
{"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "allow",
  "updatedInput": {"questions": <받은 tool_input.questions 그대로>,
                   "answers": {"<질문 문장 1>": "<label>", "<질문 문장 2>": "<label1>, <label2>"}}}}
```

- 질문 하나: 키 하나. 여러 질문: 질문마다 키 하나(키는 `question` 문장 그대로).
- multiSelect: label을 `", "`(쉼표+공백)로 이은 문자열. 배열도 받지만 문서가 말하는 쉼표 문자열로 통일한다.
- 보기에 없는 자유 답도 문자열로 넣으면 된다.
- 출력은 반드시 `sys.stdout.buffer.write(...encode("utf-8"))`, 입력은 `sys.stdin.buffer.read().decode("utf-8")`. `print`는 Windows에서 한글이 깨진다.

**S5.** AskUserQuestion은 PreToolUse에서 답한다(PermissionRequest보다 먼저 오고, 답하면 PermissionRequest가 오지 않는다). PreToolUse가 통과시킨 물음에는 PermissionRequest가 `tool_name: "AskUserQuestion"`으로 한 번 더 오므로, PermissionRequest hook은 `tool_name == "AskUserQuestion"`이면 바로 통과해야 같은 물음을 두 번 기다리지 않는다. 일반 권한 답 형식:

```json
{"hookSpecificOutput": {"hookEventName": "PermissionRequest", "decision": {"behavior": "allow"}}}
{"hookSpecificOutput": {"hookEventName": "PermissionRequest", "decision": {"behavior": "deny", "message": "<이유>"}}}
```

**S7.** Stop 입력의 마지막 답 필드: `last_assistant_message`(문자열).

**S9.** `oke start`는 작업 세션을 `--settings <파일>`(`{"env": {"OKE_WORK": ..., "OKE_HOME": ...}}`)로 띄우고 hook은 `os.environ["OKE_WORK"]`로 자기 작업을 안다. herdr와 `--bg` 둘 다 된다.

**S10.** `<claude_config_dir>`는 `CLAUDE_CONFIG_DIR`가 있으면 그것, 없으면 `~/.claude`. `<claude_config_dir>/plugins/installed_plugins.json`의 `plugins` 키 가운데 `superpowers@`로 시작하는 것이 있으면 설치된 것으로 본다(marketplace 이름에 기대지 않는다. 공식 marketplace라면 `superpowers@claude-plugins-official`). 켜짐 여부까지 보려면 `settings.json`의 `enabledPlugins["superpowers@..."]`가 `false`가 아닌지 본다. superpowers 키 자체는 이 PC에서 관찰하지 못했으므로 Task에서 superpowers가 설치된 환경으로 한 번 확인한다.

## 띄운 세션과 정리

| 세션 | 종류 | 정리 |
|---|---|---|
| `spike-herdr` (session `a9582d19-d9a5-4a8b-b410-eefeed982440`) | herdr pane `w1:p1`, herdr 세션 `spike` | `/exit` 후 `herdr session stop spike` |
| `spike-bg` (`200f74ed`) | `claude --bg` | `claude stop 200f74ed` |
| `spike-bg900` (`efda656b`) | `claude --bg` | `claude stop efda656b` |
| `spike-perm` (`b09dbb88`) | `claude --bg` | `claude stop b09dbb88` |
| `claude -p` 두 번(`0bcfa4c5`, `6798e67b`) | `-p`, StopFailure 시도 | `timeout`으로 끝남 |

정리 뒤 `claude agents --json`에 spike 세션이 없고, 시제품 hook의 python 프로세스도 남지 않았다(watcher는 `state/watch-on` 파일을 지우면 스스로 끝나게 해 두었다). 시제품 폴더의 trust 수락은 Claude Code가 `~/.claude.json`의 프로젝트 목록에 기록한다(이 폴더 한 줄).
