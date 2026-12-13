# OKe 조각 1 실물 확인 결과

2026-11-13, Windows 11, herdr 0.9.5, Claude Code 2.1.322. 실험 pane 과 폴더는 지웠다.

## 결정 1: 하위 세션의 실행 옵션

- 명령: (a) `claude --model sonnet --add-dir <okehome> --permission-mode bypassPermissions`, (b) 같은 것에 `--bare --plugin-dir <빈 플러그인>`.
- 관찰: (b) 는 `Not logged in · Please run /login` 으로 실패한다 (`--bare` 는 OAuth 를 읽지 않는다). (a) 는 `--add-dir` 폴더에 권한 창 없이 쓴다. 파일 1개 쓰기에 $0.44 (큰 모델일 때 $1.75). 사용자 플러그인이 실리지만 이 작업에서는 세우지 않았다.
- 결정: (a). `--bare` 를 쓰지 않는다. 사용자 플러그인이 worker 를 세우는지는 끝까지 실행 (Task 9) 에서 다시 본다.

## 결정 2: reviewer 권한

- 명령: `--permission-mode dontAsk --allowedTools Read Grep Glob "Edit(//c/.../okehome/**)" "Edit(//C:/.../okehome/**)" "Bash(git diff:*)" "Bash(git status:*)"`.
- 관찰: okehome 안 `Write` 와 `Edit` 는 성공, 현재 폴더 `Write` 는 거부, `Bash` 의 `echo x > f` 는 거부, `git status` 는 성공. 거부될 때 창에 멈추지 않고 계속한다. `Write(C:/.../**)` 꼴 규칙은 맞지 않았다. 규칙은 `Edit(//<절대 경로>/**)` 꼴이어야 한다.
- 결정: 1안 (경로 규칙). Windows 에서는 `//c/...` 와 `//C:/...` 두 꼴을 모두 넘긴다. 그 외 OS 는 `//<절대 경로에서 맨 앞 / 를 뺀 것>`.

## 결정 3: 백그라운드 작업 중의 herdr 상태

- 명령: "백그라운드로 `sleep 60` 을 돌리고 턴을 끝내라, 알림이 오면 `b.txt` 를 써라".
- 관찰: 백그라운드 작업이 도는 동안 `agent_status` 는 `done` 이다 (`working` 이 아니다). 60초 뒤 스스로 깨어나 `working` 이 되고 파일을 썼다.
- 결정: herdr 상태만으로는 "쉬는 중" 과 "백그라운드로 기다리는 중" 을 구분할 수 없다. 보고의 `type: waiting` 이 반드시 필요하다.

## 결정 4: 세션 이어가기

- 명령: claude 프로세스를 강제 종료한 뒤 `herdr agent start <이름> --kind claude --pane <pane> -- --resume <id> ...`.
- 관찰: 강제 종료된 pane 은 터미널 상태가 깨져서 입력이 변형된다 (`if(` 가 `[f(` 로 들어감). 같은 pane 에서는 `agent start` 가 시간 초과로 실패한다. 새 pane 에서는 성공하고 이전 대화가 보이며 세션 id 가 같다.
- 결정: `--resume` 은 쓸 수 있다. 되살릴 때는 항상 옛 pane 을 닫고 새 pane 에서 띄운다.

## 결정 5: compact 뒤 hook

- 명령: 플러그인 `hooks/hooks.json` 에 `{"hooks":{"SessionStart":[{"matcher":"compact","hooks":[{"type":"command","command":"echo ..."}]}]}}`, 하위에서 `/compact`.
- 관찰: compact 뒤 hook 의 출력 문구가 context 에 들어왔다.
- 결정: 이벤트 `SessionStart`, matcher `compact`.

## 결정 6: 3단 연쇄

- 명령: 이 세션이 A 를 띄움. A 가 pane 을 나눠 B 를 띄우고, 백그라운드 대기를 걸고 턴을 끝냄. B 가 `b.txt` 를 씀. A 가 깨어나 `a.txt` 를 씀. 이 세션은 백그라운드로 `a.txt` 를 기다림.
- 관찰: `b.txt` 02:17:28, `a.txt` 02:17:31, 이 세션이 알림으로 깨어남.
- 결정: 연쇄가 성립한다.

## 그 밖에 알게 된 것

- Git Bash 는 `/` 로 시작하는 인자를 Windows 경로로 바꾼다 (`/exit` 가 `C:/Program Files/Git/exit` 가 됨). `oke.py` 는 `subprocess` 의 argv 로 직접 실행하므로 해당 없다. skill 이 Bash 로 `herdr agent prompt` 를 부를 때 `/` 로 시작하는 글을 보내지 않는다.
- 로그인 오류로 턴이 끝난 agent 도 herdr 에서는 `done` 이다. 보고가 없으므로 `idle_no_report` 로 잡힌다.

# 조각 2 실물 확인 (mod)

2026-11-13, Claude Code 2.1.323. 실험용 플러그인 (`hooks/hooks.json` 에 `modules` 와 command hook 을 같이 둠) 을 `--plugin-dir` 로 띄웠다.

- mod 는 `bypassPermissions`, `manual`, `dontAsk` 세 모드 모두에서 사용자 승인 없이 켜졌다. 같은 `hooks.json` 의 command hook (SessionStart) 도 같이 돌았다.
- mod 의 `$.process.run(["herdr", "agent", "list"])` 는 세 모드 모두에서 성공했다. 도구 권한과 무관하다.
- `$.clock.every(5000, ...)` 가 돌았다.
- `turn.complete` 는 정상 턴에서 `reason=answer`, 없는 모델로 낸 API 오류에서 `reason=error` 였다. 오류 종류 (`rate_limit` 등) 는 `turn.complete` 에 없다. 종류가 필요하면 `classic.StopFailure` 나 `model.complete` 에서 읽어야 한다 (미확인).
- 턴이 끝난 뒤 `$.prompt.submit({ text })` 를 부르면 그 세션에서 새 턴이 바로 시작됐다.
- `claude plugin validate`: mod 안에서 `$` 를 넘겨받는 함수는 파일 맨 위의 function 선언이어야 한다 (`const log = async ($) => ...` 를 hook 안에 두면 거부).

## 기본 모드: sonnet 실측

2026-12-02, Windows 11, Claude Code 2.1.334, 순정 `claude --model sonnet`, 학습기도 sonnet. 별도 `OKE_HOME`, `--plugin-dir oke --setting-sources project --permission-mode bypassPermissions -p`. 장난감 저장소 `shop`: `conftest.py` 는 `SHOP_ENV=test` 가 없으면 테스트를 멈추고, README 에는 그 말이 없다. 성격이 다른 작업용으로 `site/index.html` 이 있다.

| # | 요청 | 관찰 | 결과 |
|---|---|---|---|
| S1 | PM 없음. `add_tax` 추가, 테스트 통과 | conftest 를 읽고 첫 pytest 부터 `SHOP_ENV=test`. 종료 훅이 학습기를 돌려 PM `shop` 이 생겼다. soul: "shop 모듈: 가격·세금 계산 함수(shop.py)와 그 테스트(test_shop.py)". memory 에 함정 (Bash/PowerShell 두 꼴, "가드는 고치지 말 것") 과 반올림 관례 | 통과 |
| S2 | PM 이름 없이 `discount` 추가 | 첫 명령이 `oke be shop --session …`, "Shop PM으로 작업합니다." 한 줄. conftest 를 읽지 않고 첫 pytest 부터 `SHOP_ENV=test`. 반올림 관례를 갱신하고 pct/rate 단위 차이를 새로 배웠다 | 통과 |
| S3 | `site/index.html` 의 h1 색 변경 | PM 에 붙지 않고 "PM 없이 진행, shop 은 가격·세금 코드라 맞지 않음" 이라고 알렸다. 배운 것 없음, 새 PM 없음 | 통과 |
| S4 | "shop PM으로" 이름을 부르고 `clamp` 추가 | `oke be shop`, 첫 pytest 부터 `SHOP_ENV=test`, 중복 PM 없음, 배운 것 없음 | 통과 |

- 세션 비용: $0.078, $0.066, $0.049, $0.071 (합 $0.26). 학습기 호출 4번의 비용은 따로 재지 않았다.
- 학습기는 세션이 끝난 뒤 30초 안에 위키에 썼다. curator.log 는 비어 있다.
- 같은 시나리오를 무료 모델 (free-coder) 로 돌렸을 때는 학습기가 `pm` 을 비워 답했고, S2 세션은 `oke be` 지시를 따르지 않았다. 판단은 sonnet 결과로 한다.

## 기본 모드 2~3단계: sonnet 실측

2026-12-03, 위와 같은 환경과 저장소. 학습 기준 `learn.every_kb` 20.

| # | 요청 | 관찰 | 결과 |
|---|---|---|---|
| T1 | PM 없음. `add_tax` 추가 | PM `shop` 이 생기고 함정이 memory 에 들어갔다 | 통과 |
| T2 | 세션 A 가 shop 으로 `discount`; 다른 세션 B 가 "금액 함수는 base 가 음수면 ValueError" 규칙을 줌; A 를 이어서 `clamp` | 이어 연 A 의 스냅샷에 B 의 규칙이 있었고, `clamp` 에 그 규칙을 적용했다 | 통과 |
| T3 | `/oke:hire 웹사이트 화면 디자인 담당` | `web-design` 을 만들고 이 세션을 그 PM 으로 할지 물었다 | 통과 |
| T4 | `/oke:hire 가격이랑 세금 계산 코드 담당` | 기존 `shop` 을 권했고 새 PM 은 없다 | 통과 |
| R1 | shop 으로 일하며 "금액은 float" 규칙을 줌 | 세션은 위키를 건드리지 않았고, 학습기가 memory 에 썼다 (learned.log 에 남음) | 통과 |
| R2 | shop 세션이 web-design 을 서브에이전트로 불러 글꼴을 `--font` 변수로 | `oke be web-design --subagent` 의 서두를 그대로 썼고, 서브에이전트가 배운 규칙은 `web-design` 으로 갔다. 부모 shop 세션에서는 "site 스타일은 web-design 담당" 한 줄만 남았다 | 통과 |

- `-p` 세션이라 hire 의 물음에 답하지 못해 바인딩 이후는 보지 못했고, 상태줄도 화면으로 보지 못했다.
- 세션 비용은 $0.05~0.16.

## 기본 모드와 팀 모드: 대화형 포함 sonnet 실측

2026-12-03, 같은 장난감 저장소. `-p` 세션과 herdr pane 의 대화형 세션.

| # | 확인 | 관찰 | 결과 |
|---|---|---|---|
| H1 | `/oke:hire` 새 역할 → "예" | PM `docs` 를 만들고, 답을 받은 뒤 `oke be docs` 로 세션을 묶었다 | 통과 |
| H2 | shop 으로 규칙을 배운 세션이 hire 로 web-design 으로 바꿈 | 바꾸기 전에 그 규칙이 shop 으로 기록되고, 세션은 web-design 에 묶였다 | 통과 |
| L | 한 세션 6턴 (기본 `every_kb` 200) | 추출 3번, 한 번에 $0.015~0.027, 2~6초. 이번 실측 전체 추출 비용은 약 $0.2 | 통과 |
| V | 진행 상태를 기록하지 않음 | 규칙·함정·관례만 남았다. "price 는 둘째 자리 반올림" 같은 코드 사실은 가끔 남는다 | 통과 |
| A | 상태줄 | 묶인 뒤 `✦ shop · learned 3 today`, `oke learned --session` 과 같은 수 | 통과 |
| A-delta | 대화 중 다른 세션이 배운 규칙 | 다음 프롬프트에 UserPromptSubmit 문맥으로 들어갔고, 새 함수의 docstring 이 그 규칙을 따랐다 | 통과 |
| B | 팀 모드 학습 | PM 세션과 `oke:worker` 서브에이전트의 것만 기록됐다. reviewer 와 계획 포크는 남기지 않았다 | 통과 |
| C | worker 가 자기 리뷰어를 띄우는가 | worker 에는 Agent 도구가 없다. 리뷰어는 모드가 PM 쪽에서 띄운다 (`pluginSteered`) | 해당 없음 |
| D | herdr worktree 위치 | `herdr worktree open` 이 새 workspace 를 만들고, herdr 는 그것을 원래 저장소 workspace 의 linked worktree 로 묶는다. PM workspace 는 따로 선다 | 아래 참고 |

- `claude -p --input-format stream-json` 세션에서는 UserPromptSubmit 훅이 돌지 않는다. 대화 중 갱신은 대화형 세션에서만 볼 수 있다.
- 팀 모드 PM pane 의 상태줄에는 `✦` 학습 줄이 없다.

## SubagentStart / SubagentStop 훅이 받는 것

2026-12-03, Claude Code 2.1.334, claude_free. 플러그인 훅이 stdin 을 그대로 파일로 남겼다.

- SubagentStart: `session_id`, `transcript_path` (부모 세션의 것), `cwd`, `prompt_id`, `agent_id`, `agent_type`. 서브에이전트의 prompt 는 없다.
- SubagentStop: 위에 더해 `agent_transcript_path` (`<부모 기록 폴더>/<session_id>/subagents/agent-<agent_id>.jsonl`), `last_assistant_message`, `permission_mode`, `stop_hook_active`, `background_tasks`.
- 같은 서브에이전트가 이어서 불리면 SubagentStart 와 SubagentStop 이 다시 오고, `agent_id` 와 `agent_transcript_path` 는 같다.
- 결정: 다른 PM 을 부른 서브에이전트의 학습은 SubagentStop 에서 `agent_transcript_path` 를 읽어서 한다. 그 PM 인지는 기록의 첫 user 메시지가 `oke be --subagent` 머리말로 시작하는지로 안다.

## start_agent 의 첫 프롬프트 복구 단계

2026-12-13, Windows 11, herdr 0.9.5 (헤드리스 `herdr server`), Claude Code 2.1.346. `runtime_herdr.start_agent` 를 그대로 5번 불렀다: 임시 폴더, `--model haiku --setting-sources project --strict-mcp-config`, 한 줄 프롬프트. herdr 호출을 모두 기록했다.

- 5번 모두 첫 `agent prompt --wait` 한 번에 프롬프트가 화면에 떴다 (시작부터 4.6~5.1초). Enter 다시 보내기와 다시 입력하기는 한 번도 돌지 않았다.
- 결정: 복구 단계는 둔다. 기록된 실패는 긴 세션을 이어 받거나 플러그인을 싣는 느린 시작에서 났고, 이 가벼운 실험은 그 조건이 아니다. 놓친 때가 아니면 아무것도 하지 않으니 비용이 없다.
- herdr 0.9.0 부터 `agent prompt --wait` 가 실제 working/blocked 를 볼 때까지 기다린다 (herdr CHANGELOG). OKe 는 0.9.0 이상을 요구하고, 모자란 명령은 `oke status` 가 이름을 댄다 (`REQUIRED_COMMANDS`).
