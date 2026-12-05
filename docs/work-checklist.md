# OKe 회사 설치 및 확인 체크리스트

개인 PC (Windows, herdr 0.9.5) 에서는 자동 테스트와 연습용 저장소의 끝까지 실행을 마쳤다. 회사에서는 RHEL8, tcsh, 회사 Claude Code 서버에서 같은 동작을 하는지 확인한다.
확인 결과는 회사 밖으로 가져오지 않는다. 고칠 것이 있으면 "신뢰 창 문구가 다름" 처럼 일반적인 말로만 기억해 온다.

앞 단계가 실패하면 뒤 단계는 의미 없다. 순서대로 본다.

## 1. 반입

- [ ] `oke/` 폴더 전체를 ftp 로 반입한다 (`.claude-plugin/`, `skills/`, `commands/`, `hooks/`, `bin/`).

## 2. 환경

- [ ] `python3 --version` 이 3.6 이상
- [ ] `cd oke/bin && python3 -m unittest test_oke` 가 `OK` 로 끝난다
  - 실패하면 실패한 테스트 이름만 기억해 온다. `git` 이 없거나 오래된 경우 저장소 관련 테스트가 실패한다.
- [ ] herdr pane 안에서 `echo $HERDR_ENV` 가 `1`
- [ ] 아래 7개가 모두 도움말을 출력한다 (오류 없이). 하나라도 없으면 herdr 를 올려야 한다.
  - `herdr agent start --help`, `herdr agent prompt --help`, `herdr agent wait --help`, `herdr agent read --help`, `herdr agent send-keys --help`, `herdr pane split --help`, `herdr tab create --help`
- [ ] `cd ~ && pwd -P` 와 `echo $HOME` 이 같은가. 다르면 home 이 symlink 다. 이때 reviewer 가 report.md 를 못 쓰면 ("보고 없이 쉼" 두 번) 그 사실을 기억해 온다.
- [ ] `python3 -c "import sys; print(sys.getfilesystemencoding())"` 가 `utf-8` 인가. `ascii` 면 저장소 경로와 job 내용에 한글을 쓰지 않는다 (또는 `setenv LANG en_US.UTF-8`).
- [ ] 단위 테스트에서 symlink 테스트 2개가 skip 되지 않고 통과하는가 (개인 PC Windows 에서는 skip 됨).

## 3. 시작

- [ ] herdr pane 에서 `claude --plugin-dir <반입 경로>/oke` 실행 후 `/oke:team`
  - 기대: "OKe 준비됨" 한 줄. 팝업 없음.
  - "herdr 명령이 없음" 이 나오면 2장의 herdr 확인으로 돌아간다.
- [ ] `~/.oke/state.json` 이 생기고 `orchestrator.pane` 에 현재 pane id 가 있다

## 4. 전부 허용 모드 (가장 중요)

기본 설정 (`balanced`) 은 PM 을 `--permission-mode bypassPermissions` 로 띄운다. 회사 관리 설정이 이 모드를 막을 수 있다.

- [ ] herdr pane 에서 `claude --permission-mode bypassPermissions` 가 뜨는가
  - 거부되거나 경고 창에서 멈추면: `~/.oke/config.json` 에 `{"autonomy": "conservative"}` 를 넣는다. PM 과 그 subagent 가 명령마다 승인을 물어 orchestrator 팝업으로 올라온다. 이 경우 "전부 허용이 막힘" 을 기억해 온다 (수정 자동 승인 + 허용 목록 방식을 추가해야 함).
- [ ] 처음 뜰 때 한 번만 나오는 확인 창이 있는가. 있으면 문구의 요지를 기억해 온다.

## 5. 작업 1개 끝까지

연습용 저장소를 만든다.

```
mkdir ~/oke-toy && cd ~/oke-toy && git init
printf 'def add(a, b):\n    return a + b\n' > calc.py
git add -A && git commit -m init
```

orchestrator 에게 지시: `~/oke-toy 저장소에 sub(a, b) 함수와 unittest 를 추가해줘. 성공 기준: python3 -m unittest 통과.`

어느 PM 에 맡길지 묻는 팝업에서 "새 PM" 을 고르고 이름을 `toy` 로, 설명 (200 자까지, PM 의 `soul.md` 가 된다) 을 `연습용 toy 저장소` 로 준다. 경로는 PM 이 계획하면서 찾는다 (지시에 `~/oke-toy` 가 있으므로 그 폴더).

| 시점 | 확인 |
|---|---|
| 접수 뒤 | - [ ] 브레인스토밍 팝업이 없다 (지시에 경로와 성공 기준이 있다). 사이드바에 `toy` agent 가 뜬다 (자기 이름의 workspace). 신뢰 창에서 멈추지 않는다. 보드의 job 단계가 `design` 이다. `~/.oke/jobs/<job>/design.md` 가 생기고 PM 이 먼저 읽고 답한다 (크기 줄 `size: small` 등) |
| 설계 승인 | - [ ] small 이면 짧은 설계가 채팅에 나오고, normal/large 면 design.md 경로와 `## Calls I made` 가 나온다. 팝업 선택지는 승인, "승인하고 계획도 보기", 수정 요청, 나중에 결정 넷이고, 미리보기가 없어 직접 입력 칸이 있다 |
| 계획 뒤 | - [ ] "승인" 을 골랐으면 계획 승인 팝업 없이 바로 작업으로 넘어간다. "승인하고 계획도 보기" 를 골랐으면 채팅에 계획을 저장한 경로 (`~/.oke/jobs/<job>/plan.md`) 와 검토해 달라는 말이 나오고, 팝업에 job 의 경로 (`~/oke-toy`), 계획의 `## Workspace` (제자리인지 새 worktree 인지), 크기가 나온다. 선택지는 승인, 수정 요청, 나중에 결정이다. 계획에 `## Check command` 가 없고, normal/large 면 단계마다 먼저 실패할 테스트와 그 명령이 있다 |
| 승인 뒤 | - [ ] 크기와 상관없이 새 pane 이 뜨지 않는다: PM 의 작업 subagent (`oke:worker`) 가 일하고 리뷰 subagent 가 리뷰한다. 보드의 job 카드에 `<job>-worker-…` 가 working 으로 나온다 |
| 리뷰 뒤 | - [ ] orchestrator 가 변경이 어디 있는지 (폴더, 브랜치, 바뀐 파일, 커밋 안 됨) 알려 준다. `~/.oke/jobs/<job>/<job>-rv/report.md` 에 `verdict:` 와 `## Tests` 에 전체 테스트 (`python3 -m unittest`) 의 통과 결과가 있고, 수용 기준마다 근거가 있다. worker 의 report 에 `## Test output` (명령, 출력 끝, `exit code: 0`) 이 있다 |
| 끝난 뒤 | - [ ] `git -C ~/oke-toy log --oneline` 에 새 commit 이 없고 바뀐 파일은 커밋 안 된 채로 있다 (커밋을 부탁하지 않았다), PM 세션의 훅이 돌린 추출기가 배운 것이 있으면 `~/.oke/wiki/pms/toy/log.md` 에 줄이 늘고, `~/.oke/archive/` 에 job 폴더 |

멈추는 경우의 확인:

- [ ] agent 가 "보고 없이 쉼" 으로 두 번 올라오면: 그 pane 의 화면에 API 오류가 있는지 본다. 있으면 서버 문제이고 OKe 문제가 아니다 (자동 부활은 다음 조각).
- [ ] tcsh 에서 pane 에 입력된 시작 명령이 깨져 보이면 그 사실만 기억해 온다.

## 5-1. 질문 하나

orchestrator 에게: `~/oke-toy 의 add 는 음수도 되나?`

- [ ] 일반 job 으로 접수된다 (조사 job 을 따로 묻지 않는다). PM 이 읽기만 하고 답한다: 설계, 승인 팝업, worktree, worker, reviewer 가 없다
- [ ] orchestrator 가 답을 알려 주고 job 을 끝낸다. 보드의 "Done" 에 사용자가 한 말과 `answered` 가 나온다
- [ ] `git -C ~/oke-toy status --short` 가 비어 있다

## 6. 끊김

- [ ] 5장을 다시 시작해 작업 subagent 가 도는 중에 PM pane 을 닫는다. orchestrator 에서 `/oke:team` 를 다시 실행한다.
  - 기대: 그 job 에 대해 "이어 하기 / 보관 / 그대로 둠" 팝업. "이어 하기" 를 고르면 PM 이 새 pane 에 다시 뜬다.
  - 개인 PC 에서는 PM 프로세스를 강제 종료한 뒤 "이어 하기" 로 PM 이 같은 세션으로 새 pane 에 돌아오는 것까지 확인했다.
  - `conservative` 모드는 개인 PC 에서 팝업 경로까지 확인했다. 동작은 하지만 agent 가 명령을 `&&` 나 `|` 로 엮을 때마다 팝업이 떠서 느리다.

## 7. job 두 개 동시에 (조각 3)

5장이 끝난 저장소에 job 두 개를 연달아 준다: "`~/oke-toy 에 mul(a, b) 함수를 추가해줘`", "`~/oke-toy 에 div(a, b) 함수를 추가해줘`" (같은 `calc.py` 를 고치므로 두 번째를 merge 하면 충돌이 날 수 있다). 경로를 말했으므로 PM 을 묻는 팝업에서는 `toy` 가 추천으로 맨 위에 있다.

- [ ] PM 은 `toy` 한 명만 뜨고, worktree 가 job 마다 하나씩 생겨 job 이름의 workspace 로 열리고, herdr 사이드바에서 저장소 workspace 아래에 붙는다. 저장소 workspace 가 없었으면 먼저 생긴다. worker 는 그 workspace 의 첫 탭, 리뷰어는 바로 다음 탭이다
- [ ] 설계 승인 팝업은 job 마다 따로 뜨고, 나머지 대기 건수를 한 줄로 알린다
- [ ] 두 번째 job 은 첫 job 이 끝나기를 기다리지 않고 설계 승인을 묻는다. 두 job 이 각자 worktree 에서 끝나고 main 은 그대로다. 변경은 각 worktree 에 커밋 안 된 채로 있다
- [ ] `~/.oke/inbox/<agent>/read/` 에 배달된 메시지가 남아 있다 (수신함 배달은 `oke wait` 가 한다. mod 가 없어도 된다)
- [ ] 한 job 의 "나중에 결정" 을 고르면 그 job 은 다시 묻지 않고, 다른 job 은 계속 묻는다

## 8. 정리

- [ ] 연습이 끝나면 orchestrator 에게 "PM toy 지워" 라고 한다. PM 폴더, 수신함, wiki 는 지우지 않고 `toy.removed-<시각>` 으로 옮겨진다. 그다음 `rm -rf ~/oke-toy ~/.oke/archive ~/.oke/pms/toy.removed-* ~/.oke/wiki/pms/toy.removed-*` (수신함은 `pms/toy.removed-*/inbox` 안에 있다)
