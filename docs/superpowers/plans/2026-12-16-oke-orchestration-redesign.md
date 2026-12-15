# 새 OKe 오케스트레이션 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** OKe를 메모리·팀 모드 제품에서 "사람이 herdr에서 세션을 다루던 방식을 자동화하는 오케스트레이션 플러그인"으로 바꾼다. 작업 하나 = superpowers 흐름을 따르는 일반 Claude Code 세션 하나. 위임 단계에 따라 사용자 대신 orchestrator가 답한다.

**Architecture:** 새 Python 모듈(`work.py`, `inbox.py`, `launch.py`, `hooks.py`, `board.py`)은 `team.py`와 메모리 코드를 전혀 import하지 않는다. 그래서 팀 모드는 마지막에 파일째 지울 수 있다. 세션 사이 연락은 파일 수신함(`~/.oke/.../inbox/`)과 `asyncRewake` command hook으로 한다. 팝업과 권한 요청은 PreToolUse/PermissionRequest command hook이 잠깐 붙잡고 `oke answer`를 기다린다. 보드는 mod(`oke/hooks/board.tsx`)의 pane이다. 세션 배치는 기존 `runtime_herdr.py`/`runtime_bg.py`를 그대로 쓴다.

**Tech Stack:** Python 3.8+ (표준 라이브러리만), Claude Code command hooks, Claude Code mod(TSX, `claude plugin test oke`), herdr(있으면), `claude --bg`(없으면), git.

**Spec:** `docs/superpowers/specs/2026-12-16-oke-orchestration-redesign.md` (2.x 결정 + 3장의 "정함" 항목이 우선)

## Global Constraints

- Python 3.8 호환, 표준 라이브러리만 쓴다. CI 행렬(ubuntu 3.8/3.12, macOS 3.12, Windows 3.12)을 통과해야 한다.
- 새 모듈은 `team`, `basic`, `learn`, `wiki`, `recall`, `embed`, `setup_embed`, `prov`를 import하지 않는다. 쓸 수 있는 것은 `core`, `files`, `runtime_herdr`, `runtime_bg`, `automate`뿐이다.
- 상태 파일 쓰기는 `files.write_text_atomic`/`core.write_json_atomic`로 하고, 상태를 읽고 고쳐 쓰는 구간은 `core.locked("work")`로 감싼다.
- 세션은 이름이나 세션 ID로만 식별한다. pane 번호는 herdr 재시작 뒤 다시 쓰이므로 식별에 쓰지 않는다.
- OKe는 작업 세션의 model/effort를 정하지 않는다. `--model`과 `--effort`를 절대 붙이지 않는다.
- 작업 세션은 superpowers 플러그인에 기댄다. 설치되어 있지 않으면 `oke start`가 설치 안내와 함께 실패한다.
- 커밋된 적 없는 파일은 OKe가 지우지 않는다. `clean`은 그런 파일이 있으면 거절하고 목록을 보여 준다.
- 위임 인계 전 단계는 1, 2, 3 중 하나이고 인계 후는 on/off다. 기본값은 `work.json`의 `defaults`에 둔다(`level: 1`, `handoff: false`).
- 물음 hook은 orchestrator가 없거나 죽어 있거나 단계가 1이면 **즉시** 통과한다. 답을 기다리는 시간은 config `ask_wait_seconds`(기본 300)이고, 시간이 지나면 아무것도 돌려주지 않는다. 그러면 평소처럼 사람에게 간다.
- 제품 문자열(CLI 출력, 세션에 넣는 텍스트, 스킬 문서)은 영어로 쓴다. README만 영·한 둘 다 둔다.
- 마지막에 잔재가 0이어야 한다(Task 14).

## Review Focus

1. **orchestrator가 없거나 죽었을 때 단계 2·3의 세션**: 물음 hook이 300초를 기다리지 않고 바로 통과해야 한다. 보드에는 "orchestrator 없음"을 띄운다. → Task 7 `test_ask_passes_at_once_without_live_orchestrator`
2. **수신함 경쟁**: 쪽지를 넣는 순간 watcher가 읽거나 watcher 둘이 동시에 돌아도, 쪽지는 정확히 한 번 전달된다. → Task 5 `test_two_watchers_one_delivery`, `test_note_posted_during_take_is_kept`
3. **커밋 안 된 파일이 있는 worktree의 clean**: 거절하고 파일 목록을 보여 주며, 아무것도 지우지 않는다. → Task 6 `test_clean_refuses_untracked_and_lists_them`
4. **herdr 재시작 뒤 pane 번호 재사용**: 다른 세션의 pane을 이 세션으로 보지 않는다. → Task 4 `test_same_agent_ignores_reused_pane`
5. **한글과 Windows 경로**: 쪽지와 물음의 한글이 UTF-8로 오가고, `C:\...` 경로의 worktree 안·밖 판정이 맞다. → Task 5 `test_korean_note_roundtrip`, Task 7 `test_outside_worktree_windows_paths`

---

## Phase 0: 시제품

### Task 1: hook 시제품(spike)과 결과 기록

버리는 코드다. 시제품 코드는 커밋하지 않고 결과 문서만 커밋한다.

**Files:**
- Create: `docs/superpowers/specs/2026-12-16-oke-hook-spike-results.md`
- 시제품 작업 폴더: 세션 scratchpad 안의 임시 저장소(커밋하지 않음)

**Interfaces:**
- Produces: 아래 S1~S10의 답. Task 5·6·7은 이 결과를 따르고, 결과가 "아니오"인 항목은 그 Task에 적힌 대체안을 쓴다.

- [ ] **Step 1: 확인용 플러그인 만들기.** 임시 플러그인 하나에 command hook(Python 한 파일)을 단다: `Stop`·`SessionStart`(asyncRewake: true), `PreToolUse`(matcher `AskUserQuestion`), `PermissionRequest`, `StopFailure`. 각 hook은 입력 JSON을 파일로 남긴다.
- [ ] **Step 2: 아래를 하나씩 확인하고 결과 문서에 적는다.** 각 항목에 예/아니오, 본 것, 쓴 명령, Claude Code 버전을 적는다.
  - S1 asyncRewake를 받는 이벤트: `Stop`과 `SessionStart`에서 받는지, exit 2이면 쉬고 있는 세션이 깨어나는지, stderr 내용이 어떻게 보이는지
  - S2 asyncRewake hook의 `"timeout"`에 86400을 줄 수 있는지, 넘으면 어떻게 되는지
  - S3 rewake로 들어온 `[OKe] The user sent this from the OKe board: commit this`를 세션이 사용자 지시로 받아 실행하는지. 받지 않으면 문구 후보 세 개를 시험한다
  - S4 PreToolUse `updatedInput.answers`의 형식: 질문 하나, 여러 개, multiSelect(쉼표로 이은 label인지 배열인지)
  - S5 AskUserQuestion에도 PermissionRequest가 오는지
  - S6 PreToolUse hook이 오래 기다리는 동안 화면이 어떻게 보이는지, Esc를 누르면 hook이 어떻게 되는지, `"timeout": 900`이 지켜지는지
  - S7 Stop 입력에 `last_assistant_message`(또는 같은 구실을 하는 필드)가 있는지
  - S8 같은 hook이 `claude --bg` 세션과 herdr pane 세션 양쪽에서 똑같이 도는지
  - S9 `--settings <file>`의 `env`(OKE_WORK, OKE_HOME)가 hook 프로세스에 들어오는지
  - S10 superpowers 설치를 판정하는 방법: `<claude_config_dir>/plugins/installed_plugins.json`의 키 형태
- [ ] **Step 3: 커밋.** `git add -- docs/superpowers/specs/2026-12-16-oke-hook-spike-results.md && git commit -m "docs: hook spike results for the OKe redesign" -- docs/superpowers/specs/2026-12-16-oke-hook-spike-results.md`
- [ ] **Step 4: 멈추고 사용자에게 보고.** S1이나 S3가 "아니오"이면 세션을 깨우는 방식(스펙 Q5)을 다시 정해야 하므로, 다음 Task로 넘어가지 않는다.

---

## Phase 1: 메모리 코드 삭제

### Task 2: 메모리 Python 코드와 테스트 삭제

**Files:**
- Delete: `oke/bin/basic.py`, `learn.py`, `wiki.py`, `recall.py`, `embed.py`, `setup_embed.py`, `prov.py`
- Delete: `oke/bin/test_basic.py`, `test_learn.py`, `test_embed.py`, `test_prov.py`, `test_recall.py`, `test_share.py`, `test_wiki.py`
- Delete: `bench/` 전체
- Modify: `oke/bin/oke.py`, `oke/bin/core.py`, `oke/bin/team.py`, `oke/bin/test_oke.py`, 그 밖에 위 모듈을 import하는 테스트, `.github/workflows/ci.yml`
- Keep: `oke/bin/files.py`. 스펙 2.1은 이 파일을 메모리 목록에 넣었지만 `core`, `runtime_bg`, `automate`가 쓰는 공용 코드다.

**Interfaces:**
- Produces: `core.py`에 `wiki` import, `pm_wiki_path`, `wiki_dir`, `shared_wiki`, `about_problem`, `memory_snapshot`, `rules_block`, `main_basic`, config `wiki_path`가 남지 않는다. `oke.py`는 `BASIC_COMMANDS`와 `setup embeddings` 분기 없이 모든 명령을 `team.main`으로 보낸다(Task 12까지).

- [ ] **Step 1: 파일 삭제.** 위 파일과 `bench/`를 지우고, CI에서 `bench/memory` 단계를 뺀다.
- [ ] **Step 2: 메모리 호출 끊기.**
  - `team.py`: `wiki`, `learn`, `basic`을 import하는 곳과 그것을 부르는 곳을 모두 지운다. 대상은 wiki 명령, `pm soul/export/import`, `record_wiki_use`, `clean_wikis`, `daily_wiki_cleanup`, `seal_snapshot`, 보드의 `learned`, tick `self`다.
  - `write_pm_assignment`는 메모리 스냅샷을 빼고 header만 쓴다.
  - `launcher_bypasses`는 `basic.read_session`이 사라지므로 `False`를 돌려준다. 팀 모드는 Task 12에서 통째로 지워지니 이 정도로 둔다.
- [ ] **Step 3: 테스트 기반 정리.** `test_oke.py`의 `embed` import와 `embed.reset()`을 지우고, 메모리 전용 테스트 클래스를 지운다.
- [ ] **Step 4: 실행.** `cd oke/bin && python -m unittest discover -p "test_*.py"`를 돌린다. 기대 결과: OK. 실패하는 테스트가 메모리 동작을 단언하는 것이면 그 테스트를 지운다.
- [ ] **Step 5: 확인.** `rg -n "import (wiki|learn|basic|recall|embed|prov|setup_embed)|from (wiki|learn|basic|recall|embed|prov) " oke drill`의 결과가 없어야 한다.
- [ ] **Step 6: 커밋.** `refactor: drop the memory code (moved to claudentity)`

### Task 3: 플러그인 표면에서 메모리 삭제

**Files:**
- Delete: `oke/commands/hire.md`, `oke/commands/memory.md`, `oke/skills/learn/`, `docs/basic-mode.md`, `docs/basic-mode.ko.md`, `docs/figures/basic-session.svg`, `docs/figures/basic-session.ko.svg`, `docs/superpowers/plans/2026-12-02-basic-mode-sonnet-e2e.md`, `docs/superpowers/plans/2026-12-02-oke-basic-mode.md`, `docs/superpowers/specs/2026-11-25-role-pm-design.md`
- Modify: `oke/hooks/hooks.json`, `oke/hooks/register.tsx`, `oke/hooks/register.test.tsx`, `oke/types/index.d.ts`

- [ ] **Step 1: hooks.json의 command hook 다섯 개 삭제.** SessionStart, PreCompact, Stop, SessionEnd, SubagentStop이 대상이다. `modules`는 남긴다.
- [ ] **Step 2: mod에서 메모리 부분 삭제.**
  - band의 "learned today" 줄과 ✕(forget)
  - statusline의 memory %와 learned 값
  - `tool.check`의 `ownOkeCommand`/`OWN_COMMANDS`
  - `prompt.submit`의 `firstRecall`/`learnedNews`
  - `refreshLearned`
  - PM Agent 호출에 붙던 wiki snapshot
  - atom `learned`, `learnedOpen`, 그리고 types의 `Learned`
- [ ] **Step 3: 테스트.** 위 동작을 단언하는 mod 테스트를 지우고 `claude plugin test oke`를 돌린다. 기대 결과: pass.
- [ ] **Step 4: 실행.** Python 테스트를 다시 돌린다. 기대 결과: OK.
- [ ] **Step 5: 커밋.** `refactor: drop memory commands, hooks and mod parts`

---

## Phase 2: 새 기능을 옆에 만들기

새 명령 단어 `start`, `sessions`, `attach`, `close`, `clean`, `level`, `handoff`, `orchestrate`, `answer`, `send`, `board`, `hook`, `inbox`는 `oke.py`가 `cli.main`으로 보낸다. 팀 모드의 `attach`, `close`, `board`는 Task 4에서 team 파서에서 빠진다. 브랜치 안에서 팀 모드가 이 셋을 잃는 것은 받아들인다. main은 merge 전까지 그대로다.

### Task 4: 작업 상태와 식별(`work.py`, `cli.py`)

**Files:**
- Create: `oke/bin/work.py`, `oke/bin/cli.py`, `oke/bin/test_work.py`, `oke/bin/worktestutil.py`(새 테스트 공용 기반. `fake/herdr.py`, `fake/claude.py`를 다시 씀)
- Modify: `oke/bin/oke.py`(새 단어를 `cli.main`으로), `oke/bin/core.py`(`load_config`에 `ask_wait_seconds: 300`, `inbox_wait_seconds: 86400`, `permission_mode: None` 추가), `oke/bin/team.py`(파서에서 `attach`, `close`, `board` 제거)

**Interfaces:**
- Produces:
  - `NAME: re.Pattern` = `^[a-z0-9][a-z0-9-]{0,39}$`
  - `work_path() -> str`: `<oke_home>/work.json`
  - `load_work() -> dict`: 기본 `{"orchestrator": None, "defaults": {"level": 1, "handoff": False}, "sessions": {}}`
  - `save_work(data: dict) -> None`
  - `session_dir(name: str) -> str`: `<oke_home>/work/<name>`
  - `orchestrator_dir() -> str`: `<oke_home>/orchestrator`
  - `get_session(data, name) -> dict` (없으면 `WorkError("unknown session: <name>")`)
  - `set_level(name: Optional[str], level: int) -> None` (`name=None`이면 기본값을 바꿈)
  - `set_handoff(name: Optional[str], on: bool) -> None`
  - `level_of(data, name) -> int`, `handoff_of(data, name) -> bool`
  - `same_agent(record: dict, agent: dict) -> bool` (team.py 2363에서 옮김. 이름이나 세션 ID만 봄)
  - `caller(env: dict, hook_input: dict) -> Tuple[str, Optional[str]]`: `("work", name)` / `("orchestrator", None)` / `(None, None)`. 판정 순서: `env["OKE_WORK"]` → `hook_input["session_id"]`와 같은 세션 기록 → orchestrator 세션 ID
  - `live_sessions() -> List[dict]`: herdr `agent list`(herdr 안일 때)와 `claude agents --json --all` 행을 합친 것
  - `alive(record: dict) -> bool`
  - `orchestrator_alive(data) -> bool`
  - `class WorkError(Exception)`
  - session 기록 필드: `request, path, repo, worktree{path, branch, base_branch, id, place} | None, size, runtime, pane, session, cwd, level, handoff, started`
  - `cli.main(argv: List[str]) -> int`: 하위 명령은 Task별로 붙인다. 이 Task에서는 `sessions [--json]`, `level <name>|--default <1|2|3>`, `handoff <name>|--default on|off`

- [ ] **Step 1: 실패하는 테스트 작성**(`test_work.py`)
  - `test_defaults_when_no_file`: `load_work()["defaults"] == {"level": 1, "handoff": False}`
  - `test_level_default_and_override`: 기본값을 2로 바꾼 뒤 새 세션은 2이고, `set_level("a", 3)` 뒤 `level_of(.., "a") == 3`이며 기본값은 2 그대로다
  - `test_level_rejects_out_of_range`: 0과 4는 `WorkError`
  - `test_same_agent_ignores_reused_pane`: 기록 `{agent:"a", session:"s1", pane:"p1"}`과 agent `{name:"b", pane_id:"p1"}`은 False, `{name:"a"}`는 True
  - `test_caller_by_env_then_session_then_orchestrator`
  - `test_orchestrator_alive_false_when_unregistered_or_gone`(fake claude agents 사용)
- [ ] **Step 2: 실행해 실패 확인.** `python -m unittest test_work -v`
- [ ] **Step 3: 구현.** `work.py`와 `cli.py`를 쓰고 `oke.py`의 분기와 config 기본값을 추가한다.
- [ ] **Step 4: 실행해 통과 확인.** 전체 Python 테스트도 OK여야 한다.
- [ ] **Step 5: 커밋.** `feat(work): session state, levels and identity`

### Task 5: 수신함과 물음(`inbox.py`)

S1·S2 결과를 따른다. asyncRewake가 안 되면 이 Task의 `wait`는 그대로 두고, 깨우기만 Task 1에서 정한 대체안으로 바꾼다.

**Files:**
- Create: `oke/bin/inbox.py`, `oke/bin/test_inbox.py`
- Modify: `oke/bin/cli.py` (`inbox wait <owner>`)

**Interfaces:**
- Consumes: `work.session_dir`, `work.orchestrator_dir`
- Produces:
  - owner는 작업 이름이거나 `"orchestrator"`다. 수신함은 `<dir>/inbox/`, 읽은 쪽지는 `<dir>/inbox/read/`에 둔다.
  - `post(owner: str, kind: str, text: str, sender: str, ask: Optional[str] = None) -> str`: 쪽지 하나를 `<ts>-<rand>.json`으로 원자적으로 쓴다(임시 파일 후 rename). 필드는 `kind, text, sender, ask, at`. kind는 `say | answer | question | permission | turn-end | error`이고, sender는 `user | orchestrator | <작업 이름>`이다.
  - `take(owner) -> List[dict]`: 쪽지를 `read/`로 rename한 것만 돌려준다(rename에 실패한 쪽지는 다른 watcher가 가져간 것). 시간 순서로 돌려준다.
  - `wait(owner, timeout: float, poll: float = 1.0) -> List[dict]`: `<dir>/inbox/.watcher`에 자기 pid와 토큰을 적고, 매 poll마다 토큰이 자기 것이 아니면 `[]`로 끝낸다(새 watcher가 이어받은 것). 쪽지가 생기면 `take` 결과를 돌려준다.
  - `render(notes: List[dict]) -> str`: 문구는 아래와 같다.
    - say: `[OKe] The user sent this from the OKe board: {text}`
    - answer: `[OKe] Your user's delegate (the OKe orchestrator) answers: {text}`
    - orchestrator가 받는 쪽지: `[OKe] Session {sender} — {kind}{ (ask {ask})}:\n{text}\nLevel {level}, after-handoff {on|off}. Answer: oke answer {sender} [--ask {ask}] --basis "..." [--guess] -- "<answer>"`
  - 물음: `open_ask(name, kind, payload: dict) -> str`(id), `pending_asks(name) -> List[dict]`, `answer_ask(name, ask_id, answer: dict) -> None`(`<dir>/asks/<id>.answer.json`), `wait_answer(name, ask_id, timeout, poll=0.5) -> Optional[dict]`, `close_ask(name, ask_id)`
  - CLI `inbox wait <owner>`: `inbox_wait_seconds` 동안 기다린다. 쪽지가 있으면 `render`를 stderr에 쓰고 exit 2, 없으면 exit 0.
- [ ] **Step 1: 실패하는 테스트 작성**
  - `test_post_take_order`
  - `test_two_watchers_one_delivery`: 스레드 둘이 `wait`하고 `post` 하나를 하면, 전달된 것을 모두 합쳐 정확히 1개다
  - `test_newer_watcher_takes_over`
  - `test_note_posted_during_take_is_kept`
  - `test_korean_note_roundtrip`: `"커밋해"`
  - `test_ask_answer_roundtrip`
  - `test_wait_answer_times_out_none`
  - `test_inbox_wait_cli_exit_codes`: 쪽지가 있으면 2이고 stderr에 render 결과, 없으면 0(timeout은 config로 1초)
- [ ] **Step 2~4: 실패 확인 → 구현 → 통과 확인**
- [ ] **Step 5: 커밋.** `feat(inbox): file inbox, watcher hand-over and asks`

### Task 6: 세션 띄우기, 닫기, 정리(`launch.py`)

**Files:**
- Create: `oke/bin/launch.py`, `oke/bin/test_launch.py`
- Modify: `oke/bin/cli.py` (`start`, `attach`, `close`, `clean`), `oke/bin/runtime_herdr.py`, `oke/bin/runtime_bg.py`(`place_for_job_pm`를 `place_for_session(session: dict, near=None)`로 이름 변경. 받는 dict는 `{"name", "cwd", "folder", "git"}` 그대로. 팀 모드 호출부도 함께 바꾼다)

**Interfaces:**
- Consumes: `work.*`, `runtime_herdr.HerdrRuntime`, `runtime_bg.BgRuntime`, `core.find_claude`, `core.claude_config_dir`
- Produces:
  - `superpowers_installed() -> bool`: S10의 방식대로 판정한다
  - `choose_runtime()`: `HERDR_ENV == "1"`이면 HerdrRuntime, 아니면 BgRuntime
  - `first_prompt(request: str, where: str, size: Optional[str], worktree: Optional[dict]) -> str`. 정확한 문구는 아래와 같다.
    ```
    {request}

    ---
    (OKe) You are a work session OKe started for this request.
    - You work in {where}.{ This git worktree (branch {branch}, from {base_branch}) is ready: work here, do not make another worktree.}
    - {Size: {size} (set by whoever started you).|Judge the size once you have read the code, say it in one line, and go on.}
    - Follow the superpowers workflow as it is. Ask what you need to ask the way you would ask a person, and wait for the answer.
    ```
  - `start(name, request, path=None, worktree="auto", size=None, level=None, handoff=None) -> dict`
    - `worktree`는 `auto | new | here`. auto는 git 저장소면 new, 아니면 here다. new는 브랜치 `oke/<name>`이다.
    - 순서: 이름 검사 → superpowers 확인 → 같은 이름의 기록이나 살아 있는 세션이 있으면 거절 → worktree 생성 → 자리 정하기(`place_for_session`) → `<session_dir>/settings.json`에 `{"env": {"OKE_WORK": name, "OKE_HOME": home}}` 쓰기 → argv `["--session-id", uuid, "--name", name, "--settings", file]`(+ config `permission_mode`가 있으면 `["--permission-mode", m]`) → `rt.start(name, place, argv, first_prompt(...), trusted, registered)` → 기록 저장. `request`는 `<session_dir>/request.md`에도 쓴다.
    - level과 handoff를 주지 않으면 기본값을 따른다.
  - `attach(name) -> str`: herdr면 focus 후 `""`, bg면 `"claude attach <name>"` 안내를 돌려준다
  - `close(name) -> None`: 세션 자리를 닫는다. 기록은 남긴다.
  - `clean(name, force_branch=False) -> dict`
    - worktree에 `git status --porcelain -uall` 결과가 있으면 `WorkError`를 내고 그 목록을 보여 준다(Global Constraints).
    - 없으면 worktree를 제거하고, 브랜치는 base에 merge되었을 때만 지운다.
    - 마지막으로 기록과 `session_dir`를 지운다.
  - CLI: `start <name> (--request TEXT | --request-file F) [--path P] [--worktree auto|new|here] [--size small|normal|large] [--level 1|2|3] [--handoff on|off]`, `attach <name>`, `close <name>`, `clean <name>`
- [ ] **Step 1: 실패하는 테스트 작성**(fake herdr, fake claude, 임시 git 저장소 사용)
  - `test_start_refuses_without_superpowers`: 오류 문구에 `superpowers`와 `https://github.com/obra/superpowers`가 들어간다
  - `test_start_argv_has_no_model_or_effort`
  - `test_start_argv_session_id_name_settings`
  - `test_settings_env_has_oke_work`
  - `test_first_prompt_variants`: size가 있을 때와 없을 때, worktree가 있을 때와 없을 때
  - `test_start_in_git_makes_branch_oke_name`
  - `test_start_herdr_uses_place_for_session` / `test_start_bg_outside_herdr`
  - `test_start_refuses_taken_name`
  - `test_clean_refuses_untracked_and_lists_them`: worktree와 파일이 그대로 남아 있어야 한다
  - `test_clean_keeps_unmerged_branch`
  - `test_attach_bg_hint`
- [ ] **Step 2~4: 실패 확인 → 구현 → 통과 확인**
- [ ] **Step 5: 커밋.** `feat(launch): start, attach, close and clean work sessions`

### Task 7: 물음 hook(`hooks.py`, `hooks.json`)

S4~S9 결과를 따른다. S5가 "예"(AskUserQuestion에도 PermissionRequest가 옴)이면 `permission`에서 AskUserQuestion은 바로 통과시킨다. 그래야 같은 물음을 두 번 묻지 않는다.

**Files:**
- Create: `oke/bin/hooks.py`, `oke/bin/test_hooks.py`
- Modify: `oke/hooks/hooks.json`, `oke/bin/cli.py` (`hook <event>`)

**Interfaces:**
- Consumes: `work.caller`, `work.level_of`, `work.orchestrator_alive`, `inbox.*`, `core.load_config`
- Produces: `hook <event>`는 stdin JSON을 받아 stdout에 hook 출력 JSON을 쓴다(아무것도 안 할 때는 빈 출력, exit 0).
  - `pre-tool-use`(matcher `AskUserQuestion`)
    - work 세션이 아니거나, 단계가 1이거나, orchestrator가 죽어 있으면 즉시 통과한다.
    - 아니면 `open_ask(kind="question", payload={"questions": ...})` 후 orchestrator에 `post(kind="question", ask=id)`를 하고 `wait_answer(ask_wait_seconds)`로 기다린다.
    - 답이 오면 `{"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "allow", "updatedInput": {"questions": <원본>, "answers": <S4 형식>}}}`을 출력한다.
    - 어느 경우든 끝날 때 `close_ask`를 한다.
  - `permission-request`
    - 위와 같은 조건에, 하나가 더 붙는다. `outside_worktree(tool_name, tool_input, root) -> bool`이 True이면 즉시 통과한다(사람에게 감). 대상은 Edit/Write/NotebookEdit/Read의 경로이고, root는 기록의 `worktree.path`, 없으면 `cwd`다.
    - 답이 오면 `{"hookSpecificOutput": {"hookEventName": "PermissionRequest", "decision": {"behavior": "allow"|"deny", "message"?: str}}}`
  - `stop`
    - work 세션이면 `<session_dir>/last.json`에 `{at, kind: "turn-end", message}`(S7 필드)를 쓴다.
    - 단계가 2 이상이고 orchestrator가 살아 있으면 orchestrator에 `turn-end`를 post한다.
    - 기록에 `macro_at`이 있고 그 뒤 첫 Stop이면 `post_macro_check`를 돌리고 `macro_at`을 지운다.
  - `stop-failure`: `last.json`에 kind `error`를 쓰고, 단계가 2 이상이면 orchestrator에 `error`를 post한다.
  - `wait-inbox`(asyncRewake: true, `Stop`과 `SessionStart`, `"timeout"`은 S2 결과): 호출자가 work 세션이면 owner는 그 이름, orchestrator면 `"orchestrator"`, 둘 다 아니면 즉시 exit 0. 그 뒤로는 `inbox wait`과 같다.
  - `post_macro_check(name) -> Optional[str]`: worktree의 `git status --porcelain -uall`이 비어 있지 않으면 경고 문자열을 기록의 `warning`에 넣는다.
  - `outside_worktree`는 `core.normalize_path`로 비교한다(Windows 대소문자, 구분자).
- [ ] **Step 1: 실패하는 테스트 작성**
  - `test_ask_passes_at_once_without_live_orchestrator`: 0.5초 안에 빈 출력
  - `test_ask_passes_at_level_1`
  - `test_ask_answered_returns_updated_input`: 다른 스레드가 `answer_ask`를 하면 출력 JSON이 위 형태다
  - `test_ask_times_out_empty`
  - `test_permission_outside_worktree_passes_to_human`
  - `test_outside_worktree_windows_paths`
  - `test_stop_writes_last_and_posts_at_level_2`
  - `test_stop_posts_nothing_at_level_1`
  - `test_macro_check_flags_dirty_worktree`
  - `test_wait_inbox_ignores_plain_sessions`
- [ ] **Step 2~4: 실패 확인 → 구현 → 통과 확인**
- [ ] **Step 5: hooks.json 작성.** 이벤트마다 `sh "${CLAUDE_PLUGIN_ROOT}/bin/oke" hook <event>`를 단다. `pre-tool-use`와 `permission-request`의 `"timeout"`은 `ask_wait_seconds + 60`(기본값 기준 360)이다. `wait-inbox`는 `"async": true, "asyncRewake": true`.
- [ ] **Step 6: 커밋.** `feat(hooks): questions, permissions, turn ends and the inbox wake`

### Task 8: 답하기, 보내기, orchestrator 등록

**Files:**
- Modify: `oke/bin/cli.py`, `oke/bin/work.py`
- Create: `oke/bin/test_answer.py`

**Interfaces:**
- Produces:
  - `orchestrate()`: 호출한 세션(`CLAUDE_CODE_SESSION_ID`, herdr면 `HERDR_PANE_ID`도)을 `work.json.orchestrator`에 기록한다. 이전 기록은 덮어쓴다(한 번에 하나). 출력은 `{"orchestrator": {...}, "sessions": [...]}`.
  - `answer(name, text, ask=None, basis="", guess=False)`
    - `ask`가 있고 그 물음이 아직 열려 있으면 `answer_ask`를 한다.
      - question이면 `text`를 S4 형식으로 바꾼다. 여러 질문일 때는 `--json`으로 답 객체를 받는다.
      - permission이면 `text`가 `allow` 또는 `deny[: message]`이다.
    - 그 밖에는 `post(name, "answer", text, "orchestrator")`를 한다.
    - 어느 경우든 `<session_dir>/log.jsonl`에 `{at, by: "orchestrator", ask, text, basis, guess}`를 남긴다.
  - `send(name, text, sender="user", macro=False)`: `post(name, "say", text, sender)`. `macro=True`이면 기록에 `macro_at`을 넣고 log를 남긴다.
  - CLI: `orchestrate`, `answer <name> [--ask ID] [--json] --basis TEXT [--guess] -- <text>`, `send <name> [--macro] [--from orchestrator] -- <text>`
- [ ] **Step 1: 실패하는 테스트 작성**
  - `test_orchestrate_replaces_previous`
  - `test_answer_open_ask_writes_answer_file`
  - `test_answer_without_ask_posts_note`
  - `test_answer_logs_basis_and_guess`
  - `test_send_macro_sets_macro_at`
  - `test_answer_unknown_session_fails`
- [ ] **Step 2~4: 실패 확인 → 구현 → 통과 확인**
- [ ] **Step 5: 커밋.** `feat(work): orchestrate, answer and send`

### Task 9: `/oke:orchestrate` 스킬

**Files:**
- Create: `oke/skills/orchestrate/SKILL.md`

**Interfaces:**
- Consumes: Task 4~8의 CLI
- 내용(이 목록이 스킬의 전부이고, 스펙 문장을 그대로 옮긴다):
  1. 첫 동작은 `$OKE orchestrate`다. 이 세션이 사용자의 대리인 orchestrator가 된다. 감독자가 아니다.
  2. 띄우기: 요청을 나눌지는 사용자 말대로 하고, 세션마다 `$OKE start <name> --request-file ...`를 한다. 크기는 사용자가 말한 경우에만 `--size`로 넘긴다.
  3. `[OKe] Session ...` 쪽지를 받으면 그 세션의 단계를 보고 행동한다.
     - 1단계: 쪽지가 오지 않는다.
     - 2단계: 의도(누구를 위한 것인지, 왜, 무엇이 성공인지)를 묻는 물음이고 기록에 답이 없으면 사용자에게 올리고 답하지 않는다. 나머지는 답한다.
     - 3단계: 기록에 답이 없으면 세션이 추천한 답을 고르고 `--guess`를 붙인다.
  4. 근거를 보는 순서: `request.md` → 그 세션의 설계·계획 문서 → `log.jsonl`(이전 결정) → 저장소의 CLAUDE.md. `--basis`에 무엇을 근거로 했는지 한 줄로 적는다.
  5. 단계와 상관없이 늘 사람에게 올리는 것: worktree 밖을 건드리는 권한, 인계가 아닌 외부 전송(웹, 이슈, 댓글, 배포), 되돌릴 수 없는 일(discard, 커밋 안 된 파일 삭제, `reset --hard`, 강제 push). Bash 명령은 worktree 안에서 끝나는지 판단하고, 확신이 서지 않으면 올린다.
  6. 인계 방식 물음(로컬 merge / push+PR / 그대로 두기)은 그 세션의 인계 후 스위치가 on일 때만 답한다.
  7. 사람에게 올릴 때는 사용자에게 한 줄로 말하고 아무것도 하지 않는다. 시간이 지나면 팝업이 사람에게 간다.
  8. 사용자가 대신 한 답을 뒤집으면 `$OKE send <name> --from orchestrator -- "The premise changed: ..."`를 보낸다.
  9. 사용자 말로 스위치 조정: `$OKE level ...`, `$OKE handoff ...`
  10. 매크로("커밋해" 등)는 `$OKE send <name> --macro -- "<말>"`로 보낸다.
- [ ] **Step 1: SKILL.md 작성.** 위 내용을 그대로 넣고, `$OKE`를 정의하는 줄을 앞에 둔다(`sh "${CLAUDE_PLUGIN_ROOT}/bin/oke"`).
- [ ] **Step 2: 커밋.** `feat(skills): /oke:orchestrate`

### Task 10: 보드(`board.py`, `oke/hooks/board.tsx`)

**Files:**
- Create: `oke/bin/board.py`, `oke/bin/test_board.py`, `oke/hooks/board.tsx`, `oke/hooks/board.test.tsx`
- Modify: `oke/hooks/hooks.json`(`modules`에 `./board.tsx` 추가), `oke/hooks/register.tsx`와 `register.test.tsx`(옛 board pane, `oke:board` command.run, board tick 부분 삭제), `oke/commands/board.md`(텍스트 보드: `$OKE board`), `oke/types/index.d.ts`(새 `BoardRow` 타입. 옛 BoardPm/BoardJob/BoardNode는 Task 12에서 삭제)

**Interfaces:**
- Produces:
  - `rows() -> List[dict]`. 각 행은 `{name, state, line, level, handoff, warning, runtime, guesses}`이다.
    - `state`는 아래 순서로 정한다.
      - `stopped`: 세션이 죽었거나 `last.kind == error`
      - `waiting`: 열린 물음이 있거나, idle이고 마지막 메시지의 마지막 비어 있지 않은 줄이 `?` 또는 `？`로 끝남
      - `done`: idle이고 그 밖의 경우
      - `working`: 위 어디에도 해당하지 않음
    - `line`: waiting이면 물음 첫 줄, done이면 마지막 메시지 첫 줄, 각각 80자까지
    - `guesses`: log에서 `guess`인 항목 수
  - `header() -> dict`: `{orchestrator: "alive"|"none", defaults: {level, handoff}}`
  - CLI `board [--json]`: json이면 `{"header":..., "rows":[...]}`, 아니면 사람이 읽는 텍스트
  - board.tsx
    - pane id `oke-board`, command `oke:board`(pane 열기), 10초 주기 `oke board --json`
    - 행마다 이름, 상태, 한 줄, `L1/L2/L3` 버튼(누르면 다음 단계로, `oke level`), `handoff on/off`(`oke handoff`), 매크로 버튼 `commit`/`merge`/`review`(`oke send <name> --macro -- "<문구>"`. 문구는 각각 "Commit this.", "Merge this.", "Get a code review of this."), `go`(`oke attach`), 경고와 추정 표시
    - 맨 위에 기본 단계와 인계 후 기본값 토글, orchestrator가 없으면 그 표시
    - 상태가 `waiting`이나 `stopped`로 바뀌는 순간 `$.ui.notify`를 한 번 띄운다(스펙 2.7 "감시: 멈춤 감지 → 알림")
  - 스펙 2.6의 "테스트 종료 코드 확인"은 넣지 않는다(내 판단). OKe는 저장소마다 테스트 명령을 알 수 없다. 또 superpowers finishing은 테스트가 초록이어야 인계로 넘어가므로, 같은 확인을 세션이 이미 한다. 매크로 뒤 확인은 worktree가 깨끗한지만 본다(Task 7 `post_macro_check`).
- [ ] **Step 1: 실패하는 테스트 작성**
  - `test_board.py`: `test_state_waiting_on_open_ask`, `test_state_waiting_on_question_mark`, `test_state_done`, `test_state_stopped_on_error`, `test_guesses_counted`, `test_header_without_orchestrator`
  - `board.test.tsx`: 행 렌더, L 버튼이 `level`을 부르는지, 매크로 버튼이 `send --macro`를 부르는지, waiting으로 바뀔 때 notify를 한 번만 띄우는지
- [ ] **Step 2~4: 실패 확인 → 구현 → `python -m unittest` 와 `claude plugin test oke` 통과 확인**
- [ ] **Step 5: 커밋.** `feat(board): one row per work session, switches and macros`

### Task 11: 새 drill

**Files:**
- Modify: `drill/drill.py`, `drill/brief.md`, `drill/README.md`, `drill/test_drill.py`
- Replace: `drill/parts/*`(옛 part 전부 삭제)

**Interfaces:**
- Consumes: 지금 drill의 장치(toy repo setup, herdr workspace 시작과 dialog 답, `type_line`, `wait_for`, driver `claude -p` 루프, transcript 검색, PASS/FAIL/LOOK 표)는 다시 쓴다. `core.ORCH_NAME` import는 지운다.
- Produces: 새 part 네 개
  - part1 `small-delegated`: shop 저장소, 단계 3, 인계 후 on. small 요청 → 사람이 입력하지 않고 merge까지 간다. 확인: `oke/<name>` 브랜치가 merge됨, worktree에 쓰레기 파일이 없음, log에 orchestrator 답이 있음, 세션 transcript에 `--model`이 없음
  - part2 `normal-level2`: 단계 2. 의도를 묻는 물음 → orchestrator가 사용자(driver)에게 올리고, 방법을 묻는 물음 → orchestrator가 답한다. 계획 문서가 만들어진다. 인계 후 off → 인계 물음이 사람에게 간다
  - part3 `level1-macro`: 단계 1. orchestrator 쪽지가 0개다. driver가 보드 매크로 `commit`을 보냄 → 세션이 깨어나 커밋한다. 확인: worktree가 깨끗함
  - part4 `bg-runtime`: herdr 없이 `claude --bg`. 띄우기, 쪽지로 깨우기, `clean` 거절(커밋 안 된 파일)
  - `checks()`: 위 확인 항목. 팀 모드 개념은 하나도 쓰지 않는다.
- [ ] **Step 1: test_drill 먼저 고치기.** 새 `checks()`를 가짜 증거로 단언하는 테스트를 쓴다.
- [ ] **Step 2: drill 코드와 part 다시 쓰기.**
- [ ] **Step 3: 실행.** `python -m unittest discover -s drill -p "test_*.py"`가 OK여야 한다.
- [ ] **Step 4: 사용자와 함께 실제 drill 실행.** `python drill/drill.py all --parts 1,2,3,4`. 모델 비용이 드는 실행이므로 시작 전에 사용자에게 묻는다. 결과 표를 사용자에게 보여 준다. 실패가 있으면 고친 뒤 다시 실행한다.
- [ ] **Step 5: 커밋.** `test(drill): drill the work-session flow`

---

## Phase 3: 팀 모드 삭제

### Task 12: 팀 모드 코드, 스킬, mod, 테스트, 문서 삭제

Task 11의 실제 drill을 통과한 뒤에만 시작한다.

**Files:**
- Delete: `oke/bin/team.py`, `oke/agents/`(worker, reviewer, researcher), `oke/skills/orchestrator/`, `oke/skills/pm/`, `oke/skills/auto/`, `oke/commands/team.md`, `oke/hooks/register.tsx`, `oke/hooks/register.test.tsx`
- Delete tests: `test_oke.py`, `testutil.py`(새 기반 `worktestutil.py`가 대신함. 필요한 fake 설정은 먼저 옮김), `test_agents.py`, `test_children.py`, `test_claim_models.py`, `test_code_steps.py`, `test_done.py`, `test_fastpath.py`, `test_fewer_turns.py`, `test_flow.py`, `test_hardening.py`, `test_job_pms.py`, `test_pm_jobs.py`, `test_pms.py`, `test_watch.py`, `test_runtime_cmds.py`
- Delete docs: `docs/team-mode.md`, `docs/work-checklist.md`, `docs/overnight-2026-12-07.md`, `docs/probe-results.md`, `docs/probe-results-2026-12-06-team-slim.md`, `docs/oke-band.svg`, `docs/oke-org.svg`, `docs/make_org_svg.py`, `docs/figures/team-herdr*.svg`, `docs/figures/board.svg`, 그리고 `docs/superpowers/plans`와 `docs/superpowers/specs`의 2026-12-16 이전 파일 전부(이번 설계와 계획, spike 결과만 남김)
- Modify:
  - `oke/bin/oke.py`: 모든 명령을 `cli.main`으로 보낸다
  - `oke/bin/cli.py`: `automate` 파서를 `automate.add_parser`로 붙이고, `feedback`과 `cost`가 필요하면 옮긴다. 판단 기준: 보드나 스킬이 쓰지 않으면 지운다
  - `oke/bin/core.py`: `write_pm_assignment`, `pm_dir`, `pm_name_problem`, `all_keys`, `ORCH_NAME`, `records`, `state_path`/`load_state`/`save_state`/`EMPTY_STATE`/`KEPT_KEYS`/`RUNTIME_NAMES`(새 코드가 쓰지 않으면), config의 `models`, `lean_launch`, `effort`, `compact_min_percent`, `watch_minutes`, `allowed_models`, `theme`, `statusline`, `icons`(새 mod가 쓰지 않으면)
  - `runtime_herdr.py`, `runtime_bg.py`: `place_for_pm`, `close_spare` 등 새 코드가 부르지 않는 메서드와 PM·job 이름이 붙은 docstring과 주석
  - `oke/bin/test_runtime_bg.py`: 팀 기반 클래스 의존을 `worktestutil`로 바꾼다
  - `oke/types/index.d.ts`: BoardPm/BoardJob/BoardNode, 옛 atom 타입
  - `.github/workflows/ci.yml`
  - `drill/` 안에 남은 옛 참조
- [ ] **Step 1: 새 코드가 지울 파일을 import하지 않는지 확인.** `rg -n "import team|from team|testutil" oke/bin drill`이 지울 파일 안에서만 나와야 한다.
- [ ] **Step 2: 삭제와 수정.**
- [ ] **Step 3: core와 runtime에서 쓰지 않는 함수 찾기.** 함수마다 `rg -n "\b<name>\b" oke drill`로 확인하고, 정의 말고는 쓰는 곳이 없으면 지운다.
- [ ] **Step 4: 실행.** `cd oke/bin && python -m unittest discover -p "test_*.py"`, `python -m unittest discover -s drill -p "test_*.py"`, `claude plugin test oke`가 모두 OK여야 한다.
- [ ] **Step 5: 커밋.** `refactor: drop team mode`

---

## Phase 4: 문서, 버전, 잔재

### Task 13: README, marketplace, plugin.json, 1.0.0

**Files:**
- Modify: `README.md`, `README.ko.md`(전면 재작성), `.claude-plugin/marketplace.json`, `oke/.claude-plugin/plugin.json`

**Interfaces:**
- README 구성: 무엇인가(사람이 herdr에서 세션을 다루던 일을 자동화) / 설치(superpowers가 필요하다는 것과 그 링크. claudentity는 언급하지 않음. 스펙의 독립성 원칙과 "함께 쓰면 좋다"는 열린 질문 상태이므로, 넣고 싶으면 사용자에게 묻는다) / 세션 띄우기(herdr 안과 밖) / 크기와 superpowers 흐름 / 위임 단계 1·2·3과 인계 후 스위치, 늘 사람에게 가는 것 / 보드 / orchestrator(`/oke:orchestrate`) / 예약 실행(`/oke:automate`) / 개인정보와 비용
- description(marketplace와 plugin.json): `"Run several Claude Code sessions the way you would by hand: OKe starts each job in its own session and worktree, and answers for you only as far as you let it."`
- plugin.json `version`: `1.0.0`
- [ ] **Step 1: 작성.** README 두 개를 같은 구조로 쓴다.
- [ ] **Step 2: 링크 확인.** README에 있는 모든 상대 경로가 실제로 존재하는지 확인한다.
- [ ] **Step 3: 커밋.** `docs: OKe 1.0 — orchestration only`

### Task 14: 잔재 점검

**Files:** 점검에서 걸린 파일

- [ ] **Step 1: 이름 grep.** 아래 명령의 결과가 0줄이어야 한다(git이 추적하는 파일만, 이번 스펙·계획·spike 결과 문서는 제외).
  ```bash
  git ls-files | grep -v -e '^docs/superpowers/specs/2026-12-16-' -e '^docs/superpowers/plans/2026-12-16-' \
    | xargs rg -n -i -w -e 'pm' -e 'pms' -e 'assignment' -e 'verdict' -e 'reviewer' -e 'worker' \
      -e 'wiki' -e 'learn(ed|ing)?' -e 'recall' -e 'embed(ding)?s?' -e 'prov' -e 'hire' -e 'soul' \
      -e 'intake' -e 'basic mode' -e 'team mode' -e 'job pm' -e 'subagent_settings' -e 'review_round'
  ```
  걸린 줄은 하나씩 본다. 일반 영어 단어("worker thread" 같은)로 쓰인 것만 남기고, 남기는 이유를 커밋 메시지에 적는다.
- [ ] **Step 2: 쓰지 않는 코드.** `oke/bin`의 모든 최상위 `def`와 `class`에 대해, 정의 말고 참조가 0인 것을 찾아 지운다. 테스트에서만 쓰이는 것도 대상이다. 확인용 스크립트는 scratchpad에 두고 커밋하지 않는다.
- [ ] **Step 3: 설정 키와 상태 필드.** `core.load_config`의 키와 `work.json` 기록 필드마다 읽는 곳이 있는지 확인한다.
- [ ] **Step 4: 파일 목록.** `git ls-files`를 훑어 고아 파일(fixture, svg, `__pycache__` 추적 등)이 없는지 확인한다. `.gitignore`도 확인한다.
- [ ] **Step 5: 사용자 홈 보고.** `~/.oke` 아래에서 새 코드가 쓰지 않는 항목(`state.json`, `pms/`, `jobs/`, `archive/`, `wiki/`, `learn/`, `sessions/`, `journal/`, `backup/` 등)의 목록과 크기를 사용자에게 보고한다. **지우지 않는다.**
- [ ] **Step 6: 전체 테스트.** 세 가지 테스트 명령을 모두 다시 돌린다.
- [ ] **Step 7: 커밋.** `chore: remove leftovers of the old OKe`
- [ ] **Step 8: 브랜치 전체 리뷰.** superpowers requesting-code-review로 브랜치 전체를 리뷰받은 뒤, finishing-a-development-branch로 넘어간다.
