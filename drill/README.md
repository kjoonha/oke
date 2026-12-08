# OKe 팀 모드 drill

실제 Claude 세션으로 OKe 팀 모드를 처음부터 끝까지 돌려 보는 검증 장치예요. 사용자 역할은 LLM(드라이버)이 맡고,
마지막에 파일(상태 파일, 보관된 job, git 기록, 세션 기록)을 읽어 결과표를 만들어요.

**비용이 커요.** 여러 세션이 몇 시간 동안 돌아요. AI 사용이 무료인 환경에서만 돌리세요.

## 필요한 것
- `herdr`, `claude`, `git`, `python` (3.8 이상)이 PATH에 있어야 해요.
- Claude Code 로그인. 모든 역할이 기본으로 `sonnet`을 써요.
- 메모리 여유: 세션이 동시에 4~5개 떠요 (orchestrator, PM, worker, reviewer, 드라이버). 8GB 이상 남아 있는 게 좋아요.

## 돌리기
```
python drill/drill.py all
```
- 새 실행 폴더를 임시 폴더 아래(`oke-drill/<시각>`)에 만들고, 1~4부를 차례로 돌린 뒤 결과표를 써요.
- 끝나면 `<실행 폴더>/report.md`를 열어 보세요.
- 모델 바꾸기: `--model opus` (모든 OKe 역할), `--driver-model opus` (드라이버).
- 일부만: `--parts 1,2`. 한 부의 시간 제한: `--hours 3` (기본 3시간).

단계별로 돌릴 수도 있어요.
```
python drill/drill.py setup  --run-dir D:/drill/run1   # 장난감 저장소와 OKe 홈 (AI 없음)
python drill/drill.py start  --run-dir D:/drill/run1   # herdr 세션과 orchestrator
python drill/drill.py part 1 --run-dir D:/drill/run1   # 1부
python drill/drill.py verify --run-dir D:/drill/run1   # 결과표만 다시 만들기 (AI 없음)
python drill/drill.py stop   --run-dir D:/drill/run1   # drill의 herdr 세션 끄기
```
진행 상황은 `herdr --session oke-drill`로 붙어서 볼 수 있어요.

## 무엇을 확인하나
| 부 | 내용 |
|---|---|
| 1부 | shop에 `add_tax` 추가. 기본 흐름 전부 (설계 승인, PM, worktree와 base 브랜치 `dev`, 빈 worker + SendMessage, 리뷰, merge가 `dev`로, 쓰레기 파일 제외, PM의 정리와 보관). 장애: 계획 중인 PM에 Esc, 작업 중인 worker 강제 종료 |
| 2부 | `discount` 추가. 학습(`SHOP_ENV=test`를 worker가 처음부터 쓰는지), 90초 테스트 중 알림 없음, worker에 Esc, 인계에서 수정 요청, 나중에, PR(GitHub 없음), PM 강제 종료, job 취소 |
| 3부 | site 저장소, "묻지 말고 알아서 해"(자동 모드), small job |
| 4부 | orchestrator를 기본 권한 모드로 다시 띄워 확인 대화창에 아무도 멈추지 않는지. 마지막으로 보드, 비용, wiki, 남은 탭과 폴더 |

결과표의 각 줄은 PASS, FAIL, LOOK 중 하나예요. LOOK은 사람이 근거를 읽고 판단해야 하는 줄이에요 (예: 사용자에게 간
질문 중 오동작에 관한 것으로 보이는 것). 드라이버가 쓴 줄별 결과도 report.md 아래에 붙어요.

## 안전장치
- 모든 것이 drill 전용 herdr 세션(`oke-drill`)과 실행 폴더 안의 OKe 홈에서 돌아요. 평소 herdr 세션과 `~/.oke`는
  건드리지 않아요.
- drill의 herdr 서버는 `CLAUDE*`, `HERDR_*`, `OKE_*` 환경 변수를 지운 상태로 떠요. 그래서 drill을 Claude 세션
  안에서 실행해도 그 세션의 설정이 섞이지 않아요.
- 장난감 저장소의 원격은 실행 폴더 안의 bare 저장소예요. 실제 원격으로는 아무것도 push하지 않아요.
- 끝나도 실행 폴더는 지우지 않아요. 확인한 뒤 `stop` 하고 폴더를 지우면 돼요. `git worktree`가 만든
  `~/.herdr/worktrees/shop-*`, `site-*` 폴더가 남아 있으면 같이 지우세요.

## drill 자체 테스트 (AI 없음)
```
cd drill && python -m unittest test_drill
```
setup이 만드는 저장소, 지침의 빈칸 채우기, 결과표 판정을 손으로 만든 파일로 확인해요.

## 알려진 한계
- "보고서는 썼지만 보내지 않음", "대화창에 멈춤"은 일부러 만들기 어려워 시나리오에 없어요. 저절로 생기면 드라이버가 기록해요.
- 1부가 PM 창에 Esc를 누르면, 그 뒤로 Claude Code가 그 PM mod의 프롬프트를 거절해요(사람이 입력하기 전까지). 그래서 1부 다음에 7부를 돌리면 T1이 LOOK이고, PM은 오케스트레이터를 거쳐 알림을 받아요. 7부만 돌리면 T1을 확인할 수 있어요.
- 드라이버도 LLM이라 화면을 잘못 읽을 수 있어요. 판정은 되도록 파일로 하지만, FAIL이 나오면 근거를 꼭 읽어 보세요.
- 세션 기록은 `~/.claude/projects`(또는 `CLAUDE_CONFIG_DIR/projects`)에서 찾아요. 다른 곳에 두는 설정이면 모델과 질문
  확인 줄이 비어요.
