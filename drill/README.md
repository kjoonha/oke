# OKe drill

실제 Claude 세션으로 OKe의 작업 세션 흐름을 처음부터 끝까지 돌려 보는 검증 장치예요. 사용자 역할은 LLM(드라이버)이
맡아 orchestrator 세션 하나에게 말로 일을 시키고, 마지막에 파일(`work.json`, 세션별 `log.jsonl`, 수신함, git 기록,
세션 기록)을 읽어 결과표를 만들어요.

**비용이 들어요.** 여러 세션이 몇 시간 돌아요.

## 필요한 것
- `herdr`, `claude`, `git`, `python`(3.8 이상)이 PATH에 있어야 해요.
- Claude Code 로그인, 그리고 사용자 범위에 설치된 superpowers 플러그인(없으면 `oke start`가 거절해요).
- 메모리 여유: orchestrator, 작업 세션, 드라이버가 동시에 떠요.

## 돌리기
```
python drill/drill.py all
```
- 새 실행 폴더를 임시 폴더 아래(`oke-drill/<시각>`)에 만들고, 1~4부를 차례로 돌린 뒤 `<실행 폴더>/report.md`를 써요.
- 모델: `--model`(drill이 띄우는 orchestrator, 그리고 환경 변수 `ANTHROPIC_MODEL`로 작업 세션), `--driver-model`(드라이버).
  기본은 둘 다 `sonnet`. OKe 자신은 모델을 정하지 않아요.
- 일부만: `--parts 1,2`. 부마다 시간 제한: `--hours 1`(기본 1시간). 시간이 다 된 부는 FAIL 줄을 남기고 다음 부로
  넘어가요. 한 부가 오류로 멈춰도 나머지는 돌아요.

단계별로도 돌릴 수 있어요.
```
python drill/drill.py setup  --run-dir D:/drill/run1   # 장난감 저장소와 OKe 홈 (AI 없음)
python drill/drill.py start  --run-dir D:/drill/run1   # herdr 세션과 orchestrator(/oke:orchestrate)
python drill/drill.py part 1 --run-dir D:/drill/run1   # 1부
python drill/drill.py verify --run-dir D:/drill/run1   # 결과표만 다시 만들기 (AI 없음)
python drill/drill.py stop   --run-dir D:/drill/run1   # drill의 herdr 세션 끄기
```
`macro --run-dir D NAME TEXT`는 보드의 매크로 버튼(`oke send NAME --macro`)을 대신 눌러요. 3부 드라이버가 써요.
진행 상황은 `herdr --session oke-drill`로 붙어서 볼 수 있어요.

## 무엇을 확인하나
| 부 | 내용 |
|---|---|
| 1부 small-delegated | shop에 `add_tax`. 단계 3, 인계 후 on. 사람이 세션에 아무것도 치지 않고 `dev`에 merge까지. orchestrator 답이 log에 남는지, worktree에 쓰레기가 없는지, 띄운 명령에 `--model`이 없는지 |
| 2부 normal-level2 | 의도가 모호한 "할인 기능". 단계 2. 의도 물음은 사용자에게, 방법 물음은 orchestrator가. 계획 문서. 인계 후 off라 인계 물음이 사람에게 |
| 3부 level1-macro | site 제목 바꾸기. 단계 1이라 orchestrator 쪽지 0개. 드라이버가 매크로 "Commit this."를 누르면 세션이 깨어나 커밋하고 worktree가 깨끗한지 |
| 4부 bg-runtime | 드라이버 없이 drill이 herdr 밖에서 `oke start` → `claude --bg`. `claude agents`에 보이는지, 쪽지로 깨어나는지, 커밋 안 된 파일이 있으면 `oke clean`이 거절하는지 |

결과표의 각 줄은 PASS, FAIL, LOOK, NOT RUN이에요. LOOK은 사람이 근거를 읽고 판단할 줄이에요. 드라이버가 쓴 줄별
결과도 report.md 아래에 붙어요.

## 안전장치와 사정
- 모든 것이 drill 전용 herdr 세션(`oke-drill`)과 실행 폴더 안의 OKe 홈(`OKE_HOME`)에서 돌아요. 평소 herdr 세션과
  `~/.oke`는 건드리지 않아요. herdr 서버는 `CLAUDE*`, `HERDR_*`, `OKE_*` 환경 변수를 지운 상태로 떠요.
- orchestrator는 `--plugin-dir <저장소>/oke`로 뜨고, OKe가 띄우는 작업 세션에도 OKe가 같은 `--plugin-dir`을
  붙여요. 그래서 이 체크아웃의 OKe hook이 그대로 돌아요.
- 4부는 `<run>/site`를 Claude Code가 믿는 폴더로 한 번 만들어요(herdr 창에서 `claude`를 띄워 신뢰 대화에 답하고
  나감). 4부가 끝날 때(그리고 `stop`에서) drill이 더한 항목만 `~/.claude.json`에서 지워요. 원래 있던
  항목과 다른 키는 그대로예요.
- 장난감 저장소의 원격은 실행 폴더 안의 bare 저장소예요.
- 끝나도 실행 폴더는 지우지 않아요. 확인한 뒤 `stop` 하고 폴더를 지우세요. `~/.herdr/worktrees/shop*`, `site*`가
  남아 있으면 같이 지우세요.

## drill 자체 테스트 (AI 없음)
```
python -m unittest discover -s drill -p "test_*.py"
```
setup이 만드는 저장소, 지침의 빈칸, 결과표 판정을 손으로 만든 파일로 확인해요.

## 알려진 한계
- 드라이버도 LLM이라 화면을 잘못 읽을 수 있어요. 판정은 되도록 파일로 하지만 FAIL이면 근거를 꼭 읽어 보세요.
- "의도 물음이 사용자에게 갔다"(2-INTENT)는 파일로는 orchestrator 답의 근거(basis)에 사용자가 나오는지로만 봐요.
  없으면 LOOK이고 드라이버의 줄을 읽어요.
- `--model`이 없는지(1-NO-MODEL)는 1부가 끝날 때 herdr로 읽은 작업 세션 프로세스의 명령줄로 봐요. 그때 세션이
  꺼져 있으면 LOOK이에요.
- 세션 기록은 `~/.claude/projects`(또는 `CLAUDE_CONFIG_DIR/projects`)에서 찾아요.
