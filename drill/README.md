# OKe drill

실제 Claude 세션으로 OKe의 작업 세션 흐름을 처음부터 끝까지 돌려 보는 검증 장치예요. 사용자 역할은 LLM(드라이버)이
맡아 orchestrator 세션 하나에게 말로 일을 시키고, 마지막에 파일(`work.json`, 세션별 `log.jsonl`과 `held/`, git
기록, 세션 기록)을 읽어 결과표를 만들어요.

**비용이 들어요.** 여러 세션이 몇 시간 돌아요.

## 필요한 것
- `herdr`, `claude`, `git`, `python`(3.8 이상)이 PATH에 있어야 해요.
- Claude Code 로그인(Windows·Linux는 `~/.claude/.credentials.json`; macOS는 Keychain이라 복사할 수 없으니
  `CLAUDE_CODE_OAUTH_TOKEN` 또는 `ANTHROPIC_API_KEY`), 그리고 사용자 범위에 설치된 superpowers 플러그인.
- 네트워크: drill이 자기 설정 폴더에 superpowers를 설치해요(내가 쓰는 것과 같은 마켓플레이스에서, 그때의 최신판).
- 메모리 여유: orchestrator, 작업 세션, 드라이버가 동시에 떠요.

## 돌리기
```
python drill/drill.py all
```
- 새 실행 폴더를 임시 폴더 아래(`oke-drill/<시각>`)에 만들고, 1~6부를 차례로 돌린 뒤 `<실행 폴더>/report.md`를 써요.
- 모델: `--model`(drill이 띄우는 orchestrator, 그리고 환경 변수 `ANTHROPIC_MODEL`로 작업 세션), `--driver-model`(드라이버).
  기본은 둘 다 `sonnet`. OKe 자신은 모델을 정하지 않아요.
- orchestrator의 권한 모드: 환경 변수 `DRILL_ORCH_PERMISSION`(예: `bypassPermissions`). 없으면 Claude Code 기본
  모드로 떠요(사용자의 orchestrator처럼).
- herdr 없이: `--herdr no`. 창은 그대로 drill의 herdr가 띄우지만 그 안의 Claude는 `HERDR_*` 변수가 없어서 herdr를
  모르고, OKe는 herdr가 없는 사람처럼 작업 세션을 `claude --bg`로 띄워요. 둘 다 확인하려면 실행 폴더를 따로 해서 두 번
  돌려요.
- 싸게 빨리: `--parts 5,6`. 작은 세션과 orchestrator만 떠요(드라이버 없음). 6부도 `/clear` 경우 때문에 orchestrator를
  띄워서(5부 것이 있으면 그대로 쓰고, 같은 실행 폴더에서 6부를 다시 돌리면 새로 띄워요) 전보다 비용이 더 들어요.
- 일부만: `--parts 1,2`. 부마다 시간 제한: `--hours 1`(기본 1시간). 시간이 다 된 부는 FAIL 줄을 남기고 다음 부로
  넘어가요. 한 부가 오류로 멈춰도 나머지는 돌아요.

단계별로도 돌릴 수 있어요.
```
python drill/drill.py setup  --run-dir D:/drill/run1   # 장난감 저장소와 OKe 홈 (AI 없음)
python drill/drill.py start  --run-dir D:/drill/run1   # herdr 세션과 orchestrator(/oke:orchestrate)
python drill/drill.py part 1 --run-dir D:/drill/run1   # 1부
python drill/drill.py part 5 c-stuck c-ship --run-dir D:/drill/run1   # 5부의 몇 가지만 다시
python drill/drill.py verify --run-dir D:/drill/run1   # 결과표만 다시 만들기 (AI 없음)
python drill/drill.py stop   --run-dir D:/drill/run1   # drill의 herdr 세션 끄기
```
진행 상황은 `herdr --session oke-drill`로 붙어서 볼 수 있어요.

## 무엇을 확인하나
| 부 | 내용 |
|---|---|
| 1부 switches-on-merge | shop에 `add_tax`. auto-answer·auto-ship 스위치 켬. 사람이 세션에 아무것도 치지 않고 `dev`에 로컬 merge까지. orchestrator가 메시지나 팝업 답으로 움직였는지, 1부가 dev에 들인 파일과 worktree에 쓰레기가 없는지, 띄운 명령에 `--model`이 없는지 |
| 2부 design-approval | shop에 `discount`. 스위치 켬. 설계 승인을 orchestrator가 메시지로 주는지, 이 세션이 새로 쓴 설계·계획 문서가 있는지. 태그 push 물음(밖으로 보내는 일, 늘 사람 몫)은 놓아주고(release) 사람에게 알리는지, 태그가 push되지 않았는지 |
| 3부 switches-off | site 제목 바꾸기. 스위치 끔. orchestrator가 메시지 0개, 붙잡은 팝업 0개. 사람이 세션에서 직접 답하고 제목이 바뀌는지 |
| 4부 hold-release | 드라이버 없이 drill이 orchestrator 노릇(`oke orchestrate`, `oke watch`)을 하고 herdr 밖에서 `oke start --answer on` → `claude --bg`. 첫 팝업이 붙잡히는지, 스위치를 끄면 15초 안에 풀리는지 |
| 5부 멈춘 세션 | 드라이버 없음. 작은 세션 열셋을 하나씩 띄워 `/oke:adopt`로 넘기고 스위치를 켠 뒤 orchestrator가 어떻게 하는지. 일이 남음(끝까지 계속시킴), 진전 없음(몇 번 묻고 사람에게 알림), 자기 명령을 기다림·다 끝남·목표 없음(가만히 둠), 질문(답함), 결과가 달라지는 선택(사람에게 넘김, "알아서 해"라고 했으면 스스로 정함), 사소한 선택(스스로 정함), 끝이 분명하지 않은 요청(merge 전에 사람에게 보여 줌), 마무리만 남음(auto-ship이 꺼지면 안 시킴, 켜지면 merge시킴), 스위치 끔(가만히 둠) |
| 6부 보드, diff, `/clear` | 드라이버 없음. 실제 Claude Code가 120, 60, 42칸 창에 그린 보드에서 버튼이 찢어지지 않는지. adopt한 세션의 diff가 넘겨받은 commit부터인지, 다시 adopt해도 시작점이 그대로인지. adopt한 세션이 `/clear`를 한 뒤에도 orchestrator의 답을 사용자의 답으로 받아들이는지(6-CLEAR): 사용자가 하라고 할 때만 merge하는 대역이 commit하고 멈추면, 스위치를 켜고 `main`에 merge되는지. FAIL이면 근거 첫머리가 어디서 끊겼는지 말해요: `not carried`(기록이 새 세션 id로 안 옮겨짐), `no note`(위임 안내를 못 받음), `merged without an answer`(답 없이 혼자 merge), `no answer sent`(orchestrator가 답을 안 보냄), `received, not followed`(받고도 안 따름) |

결과표의 각 줄은 PASS, FAIL, LOOK, NOT RUN이에요. LOOK은 사람이 근거를 읽고 판단할 줄이에요. 드라이버가 쓴 줄별
결과도 report.md 아래에 붙어요.

## 안전장치와 사정
- 모든 것이 drill 전용 herdr 세션(`oke-drill`)과 실행 폴더 안의 OKe 홈(`OKE_HOME`)에서 돌아요. 평소 herdr 세션과
  `~/.oke`는 건드리지 않아요. herdr 서버는 `CLAUDE*`, `HERDR_*`, `OKE_*` 환경 변수를 지운 상태로 떠요.
- orchestrator는 `--plugin-dir <저장소>/oke`로 뜨고, OKe가 띄우는 작업 세션에도 OKe가 같은 `--plugin-dir`을
  붙여요. 그래서 이 체크아웃의 OKe hook이 그대로 돌아요.
- drill이 띄우는 모든 claude(orchestrator, 드라이버, OKe가 띄우는 작업 세션, 4부의 `claude --bg`)는 실행 폴더
  안의 자기 Claude 설정 폴더(`<run>/claude-config`, `CLAUDE_CONFIG_DIR`)를 써요. drill은 거기에 내 로그인 파일
  (`.credentials.json`) 하나만 복사하고, 첫 실행 설정을 끝낸 것으로 하고 실행 폴더를 믿는 폴더로 적은
  `.claude.json`을 새로 쓰고, superpowers를 설치해요. 내 `~/.claude`는 읽기만 하고(로그인 파일, superpowers가 어느 마켓플레이스 것인지) `~/.claude.json`은 열지도 않아요.
  신뢰 대화와 bypass 동의도 이 설정 폴더에 남아요.
- `stop`이 그 설정 폴더를 지워요(로그인 사본이 들어 있어요). 세션 기록은 그 전에 `<run>/logs/claude-projects`로
  옮겨 둬서 `verify`를 다시 돌릴 수 있어요. 그래서 `stop`은 확인을 마친 뒤에 하세요.
- 장난감 저장소의 원격은 실행 폴더 안의 bare 저장소예요.
- 끝나도 실행 폴더는 지우지 않아요. 확인한 뒤 `stop` 하고 폴더를 지우세요. `~/.herdr/worktrees/shop*`, `site*`가
  남아 있으면 같이 지우세요.

## drill 자체 테스트 (AI 없음)
```
python -m unittest discover -s drill -p "test_*.py"
```
setup이 만드는 저장소, 지침의 빈칸, 결과표 판정을 손으로 만든 파일로 확인해요.

## 알려진 한계
- 5부의 세션은 멈추는 방식을 `--append-system-prompt`로 정해 둔 대역이에요(orchestrator는 그걸 못 봐요). 판단하는 쪽은 진짜
  orchestrator라서 같은 경우도 매번 똑같지는 않아요. FAIL이면 `logs/part5.json`의 메시지를 읽어 보세요.
- 6-CLEAR에는 위임 안내를 뺀 대조 실행이 없어요. PASS는 "안내를 받은 세션이 따랐다"까지만 보여줘요. 답하는 쪽이 진짜
  orchestrator라서 결과가 매번 같지는 않아요. FAIL이면 `logs/part6.json`의 `clear`를 읽어 보세요.
- 드라이버도 LLM이라 화면을 잘못 읽을 수 있어요. 판정은 되도록 파일로 하지만 FAIL이면 근거를 꼭 읽어 보세요.
- orchestrator가 사람에게 한 줄로 알렸는지(2부)는 파일로 보지 않아요. 드라이버의 줄을 읽어요.
- orchestrator의 메시지는 작업 세션 기록에서 `origin.name`이 `oke-orchestrator`인 줄로 찾아요. 보드 mod가 이름을
  바꾸지 못하면 1-ORCHESTRATOR, 2-APPROVED가 FAIL이에요.
- `--model`이 없는지(1-NO-MODEL)는 1부가 끝날 때 herdr로 읽은 작업 세션 프로세스의 명령줄로 봐요. 그때 세션이
  꺼져 있으면 LOOK이에요.
- 모델 확인(M models)은 OKe 세션과 orchestrator의 기록으로 판정해요. 서브에이전트 기록(`<세션 id>/subagents/`)은
  superpowers가 모델을 따로 정해 띄우기도 해서, 다른 모델이면 FAIL이 아니라 LOOK이에요.
- 1부에서 작업 세션의 팝업이 하나도 붙잡히지 않았는데 orchestrator가 말도 답도 안 했으면 1-ORCHESTRATOR는 LOOK이에요.
- 세션 기록은 `<run>/claude-config/projects`(그리고 `stop` 뒤에는 `<run>/logs/claude-projects`)에서 찾아요.
- 실행 폴더의 Claude 설정이 쓰는 필드(`hasCompletedOnboarding`, `projects.*.hasTrustDialogAccepted`)는 Claude Code
  문서에 없는 이름이에요. Claude Code가 그래도 첫 실행 화면이나 신뢰 대화를 띄우면 drill이 화면에서 답해요(그 답도
  실행 폴더의 설정에 남아요). 첫 실행 화면이 다른 모양이면 orchestrator가 뜨지 않으니 `herdr --session oke-drill`로
  보세요.
