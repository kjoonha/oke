# OKe 회사 설치 및 확인 체크리스트

개인 PC (Windows, herdr) 에서는 자동 테스트와 sonnet e2e 를 마쳤다 (`docs/probe-results-2026-12-06-team-slim.md`). 회사에서는
RHEL8, tcsh, 회사 Claude Code 서버에서 같은 동작을 하는지 확인한다. 확인 결과는 회사 밖으로 가져오지 않는다. 고칠 것이
있으면 "신뢰 창 문구가 다름" 처럼 일반적인 말로만 기억해 온다.

앞 단계가 실패하면 뒤 단계는 의미 없다. 순서대로 본다.

## 1. 반입

- [ ] 저장소의 `oke/` 폴더 전체와 `drill/` 폴더를 반입한다 (README 의 "Install (offline)" 참고).

## 2. 환경

- [ ] `python3 --version` 이 3.6 이상 (drill 은 3.8 이상)
- [ ] `cd oke/bin && python3 -m unittest discover -p "test_*.py"` 가 `OK` 로 끝난다
  - 실패하면 실패한 테스트 이름만 기억해 온다. `git` 이 없거나 오래된 경우 저장소 관련 테스트가 실패한다.
- [ ] `claude plugin test oke` (mod 테스트) 가 모두 통과한다. mod 를 지원하지 않는 Claude Code 면 여기서 멈춘다.
- [ ] herdr pane 안에서 `echo $HERDR_ENV` 가 `1`, `herdr --version` 이 0.9.5 이상
- [ ] `cd ~ && pwd -P` 와 `echo $HOME` 이 같은가. 다르면 home 이 symlink 다. 이상한 경로 오류가 나면 그 사실을 기억해 온다.
- [ ] `python3 -c "import sys; print(sys.getfilesystemencoding())"` 가 `utf-8` 인가. `ascii` 면 `setenv LANG en_US.UTF-8`.

## 3. 권한 모드 (가장 중요)

OKe 는 orchestrator 가 bypass 모드면 PM, worker, reviewer 도 bypass 로, 아니면 dontAsk (허용 목록) 로 띄운다.

- [ ] herdr pane 에서 `claude --permission-mode bypassPermissions` 가 뜨는가. 처음 한 번 나오는 확인 창은 받아들인다.
  - 회사 관리 설정이 막으면: orchestrator 를 기본 모드로 띄운다. 그러면 OKe 명령마다 허락을 묻는다 ("Yes, and don't ask again" 으로 줄일 수 있다). 하위 세션은 dontAsk 로 뜨므로 확인 창에 멈추지 않아야 한다. 멈추면 그 창의 문구 요지를 기억해 온다.

## 4. 시작

- [ ] herdr pane 에서 `claude --plugin-dir <반입 경로>/oke -n oke-orch` 실행 후 `/oke:team`
  - 기대: "OKe 준비됨" 같은 한 줄. 팝업 없음.
  - `-n oke-orch` 처럼 이름을 주는 것이 좋다. 이름이 없으면 PM 이 orchestrator 에게 SendMessage 를 보낼 수 없어 OKe 가 대신 전한다 (조금 늦다).

## 5. 작업 1개 끝까지

연습용 저장소를 만든다.

```
mkdir ~/oke-toy && cd ~/oke-toy && git init
printf 'def add(a, b):\n    return a + b\n' > calc.py
git add -A && git commit -m init
```

orchestrator 에게: `~/oke-toy 저장소에 sub(a, b) 함수와 unittest 를 추가해줘. 성공 기준: python3 -m unittest 통과.`

| 시점 | 확인 |
|---|---|
| 접수 뒤 | - [ ] PM 탭이 orchestrator 옆에 뜬다. 신뢰 창에서 멈추지 않는다. 설계 승인 팝업 (승인 / 승인하고 계획도 보기 / 변경 요청 / 나중에) 이 온다 |
| 승인 뒤 | - [ ] 저장소 workspace 아래에 job 이름의 worktree workspace 가 생기고 worker 탭이 뜬다. normal job 이면 worker 가 리뷰어 탭 (`<job>-rv`) 을 띄운다. 어느 탭도 확인 창에 멈추지 않는다 |
| 완료 뒤 | - [ ] 인계 팝업: `<기본 브랜치>에 병합` / PR / 나중에. 상태 줄에 커밋 안 된 파일 이름이 나온다. `oke board` 에 "waiting for your handover choice" |
| 병합 뒤 | - [ ] `git -C ~/oke-toy log --oneline` 에 커밋 하나, 바뀐 파일은 `calc.py` 와 테스트뿐. worktree 와 브랜치 `oke/<job>`, worker·리뷰어 탭이 정리되고 `~/.oke/archive/` 에 job 폴더. `oke cost` 에 그 job 의 달러가 있다 |

## 6. 장애 (선택)

- [ ] worker 가 일하는 중에 그 탭의 claude 를 강제 종료한다 (`kill -9`). 몇 분 안에 PM 이 새 탭에 worker 를 다시 띄우고 일을 이어 간다. 사용자에게 묻지 않는다.
- [ ] PM 이 일하는 중에 PM 탭에 Esc 를 한 번 보낸다. 몇 분 안에 orchestrator 가 PM 에게 계속하라고 하고, 사용자에게 묻지 않는다.

## 7. drill (전체 시나리오)

AI 사용이 무료라면 `drill/README.md` 대로 `python3 drill/drill.py all` 을 돌린다. 몇 시간 걸린다. 끝나면
`<실행 폴더>/report.md` 의 FAIL 과 LOOK 줄을 일반적인 말로 기억해 온다.

## 8. 정리

- [ ] orchestrator 에게 "PM toy 지워" 라고 한다. PM 의 wiki 는 `toy.removed-<시각>` 으로 옮겨진다. 그다음
  `rm -rf ~/oke-toy ~/.oke/pms/toy.removed-* ~/.oke/wiki/pms/toy.removed-*`.
