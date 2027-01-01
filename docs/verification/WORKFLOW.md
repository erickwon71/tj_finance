# verification 캠페인 운영 가이드 (공통 규칙)

설계: `docs/plans/verification_schema_two_worktree_design_2026-09-24.md`
CLI: `scripts/vq.py` (모든 명령은 `--help`)

## 1. 한눈에 보기

| | 검증 = `camp_run` | 수정 = `camp_err_review` | main |
|---|---|---|---|
| DB 계정 | `tjf_verify` (public 읽기 전용) | `tjf_fix` (public 쓰기, 스키마 변경 불가) | 관리자 |
| 하는 일 | DART 원문 vs DB 대조, 이슈 등록, fixed 이슈 재확인 | 이슈를 오류유형별 배치로 묶어 파서 수정 → 재적재 → fixed | 데일리 파이프라인, init/sync, 이관 |
| 실행 방식 | `scripts/verify_runner.sh` 가 슬롯마다 `claude -p` 1회 | 대화형 `claude`, 배치 1개 = 세션 1개 | 기존대로 |
| 이어하기 | 러너가 알아서(`vq.py claim`) | `vq.py fix-queue` | — |

모든 진행 상태는 `verification` 스키마에 있다. 세션 메모리나 마크다운은 진행상태의 근거가 아니다.

**판정 규칙의 출처와 우선순위** (2026-10-09 — 같은 규칙을 여러 곳에 적어 모델마다 판정이 갈리던 것을 정리):
1. `docs/PARSING_RULES.md` **R0-1** — 원문 그대로 적재. 원문과 다르게 싣는 것은 증명(닫힘·유일·무악화, 허용오차 표시단위×⌈항 수÷2⌉,
   같은 회사 DART 정기보고서 증거)될 때만. 증명 안 되면 인쇄된 그대로.
2. 검증 판정: `docs/verification/verify_prompt.md` 4번 판정표. 검증은 산수 사실(DB=원문, 항등식 닫힘)만 기록하고 복원 가능성은 판단하지 않는다.
3. 수정 판정: 수정 워크트리 `CLAUDE.local.md` 의 이슈별 처리 판정표(F0~F8). 증명 여부는 코드로 계산한다.
4. 우선순위: 검증은 R0-1 > `verify_prompt.md`, 수정은 R0-1 > 수정 워크트리 `CLAUDE.local.md` > 이 문서. 검증 워크트리 `CLAUDE.local.md` 에는 판정 규칙을 다시 적지 않는다.
5. 모델 간 일치 시험: 규칙을 바꾸면 `docs/verification/rule_tests/` 의 이해 시험과 실데이터 A/B(읽기 전용 시뮬레이션)를 다시 돌린다.

## 2. 상태

- 슬롯(회사 × 사업연도 × 보고서): `pending` → `in_progress`(점유, lease 2시간) → `passed` | `has_issues` | `blocked`(3회 실패. 그 슬롯의 필링이 **내용이 바뀐 채** 재적재되면 자동으로 `pending`·재시도 0회로 풀린다 — 이벤트 `unblocked_by_reload`, 2026-10-26)
- 필링(슬롯 안의 rcept): `pending` · `passed` · `has_issues` · `skipped`
- 이슈: `open → fixing → fixed → closed`, 재확인에서 틀리면 `reopened → fixing`. 오등록은 `withdraw`(open → closed).
  - 검증 계정만 가능: 등록, `fixed → closed/reopened`, `closed → reopened`
  - 수정 계정만 가능: `open/reopened → fixing`, `fixing → fixed`
  - `fixed` 는 해당 필링의 데이터가 실제로 바뀐 재적재(load_seq 증가)가 있어야만 된다
- 모든 상태 변경은 트리거가 `issue_events` / `progress_events` 에 자동 기록한다(이 이력은 수정·삭제 불가).
- ★2026-09-30 — `reopened`은 순수 신규 `open`과 fix_queue 화면에서 구분 없이 섞여 나오지만,
  이제 이력을 바로 볼 수 있다. **fix**: `vq.py issues --type <타입>`이 재오픈 건마다
  "재오픈 N회 · 직전 fix batch/commit · 마지막 재오픈 사유"를 함께 보여준다 — 같은 문제를
  몇 번째 보는 건지 먼저 확인하고, 반복 재오픈이면 처음부터 재조사하기 전에 recheck 쪽
  오판(거짓 reopen)부터 의심할 것. **verify**: `vq.py recheck`도 이슈별 과거 재오픈
  횟수를 같이 보여준다 — 1회 이상이면 reopen 처리 전에 판정 근거를 한 번 더 검토할 것
  (recheck 거짓 reopen 이 여러 차례 재발한 전례가 있다 — 관련 메모리:
  `recheck-tool-label-rename-false-reopen-2026-09-25`,
  `recheck-account-label-column-label-exact-match-false-reopen-2026-09-26`).
- ★2026-10-03 — **수정 쪽 "코드수정 불필요" 결론은 DB 로 넘긴다(텍스트 전달 금지).**
  전에는 결론이 `--exclude --note` 자유문장에만 남아, 검증 쪽이 처리하지 않았다(지엘팜텍 #86707~#86709 사례).
  이슈는 `open` 으로 fix-queue 에 남았고, 검증은 같은 셀을 다시 등록했다. 그래서 양쪽이 같은 건을 재조사하며 쿼터를 썼다.
  1. **fix**: `batch mark-fixed <id> --exclude 1,2 --verdict no_fix --note "근거"`.
     `--exclude` 에는 `--verdict` 가 필수다(`--verdict` 만 있고 `--exclude` 가 없으면 거부). `no_fix` 는 지금 DB 가 정답이라는 뜻이고,
     `defer` 는 DB 가 틀렸거나 판단을 미룬다는 뜻이다(fix-queue·batch new 에서 빠지고 '보류' 건수로만 보임, `issues --held`). 두 판정이 섞인 배치는 `--release-only` 로 한 판정씩 뺀다. 정확한 기준은 수정 워크트리 `CLAUDE.local.md`.
     no_fix 반려는 fix-queue·`issues`·`batch new` 일괄수집에서 곧바로 빠진다.
  2. **verify 러너**(모델 없음)는 매 회차 시작 전에 `vq.py withdraw-released` 를 실행한다.
     no_fix 반려를 `[withdrawn][no_fix] <fix 근거>` 로 닫는다(open → closed).
     그 필링에 남은 이슈가 없고 이슈 등록 이후 재적재도 없으면, 모델 재검증 없이 바로 pass 한다.
  3. 같은 셀(rcept·basis·statement·계정·열)을 DB 값이 같은 상태로 다시 등록하면 `issue add` 가 **등록하지 않고 건너뛴다**.
     기계 자동이슈도 마찬가지다. `show` 에는 "이미 결론난 셀" 로 표시된다.
     검증 모델(러너)은 결론난 셀을 다투지 않는다(`verify_prompt.md`). 결론에 이견이 있으면 사람이 이전 이슈를 `vq.py reopen <id> --evidence ...` 로 다툰다.
     재적재로 DB 값이 바뀌면 새 관찰로 보고 다시 등록할 수 있다.
  4. `--verdict` 도입 전에 반려된 것(태그 없음)은 no_fix 와 defer 가 섞여 있다. 그래서 일괄 처리하지 않는다.
     no_fix 로 확인된 것만 `vq.py withdraw-released --ids 1,2,...` 로 처리한다(검증 계정 또는 admin).

## 3. 재적재와 검증이 섞이지 않는 장치 (자동)

1. report_lines 에 걸린 트리거가 커밋 시점에 필링마다 **내용 해시**를 계산한다. 내용이 바뀌었을 때만 `load_seq` 가 +1 되고,
   `filing_load_events` 에 누가(워크트리), 어떤 코드(git commit), 왜(reason) 바꿨는지 남는다.
   같은 결과로 다시 파싱하면 아무것도 바뀌지 않는다.
2. 점유(lease) 중인 슬롯의 필링을 수정 계정이 바꾸려 하면 트리거가 커밋을 거부한다.
   `batch reload` 는 그 건을 `deferred` 로 두었다가 다음 실행 때 다시 시도한다.
3. 점유 중에 적재가 바뀌면(데일리 파이프라인 등) `pass`/`issue add` 가 거부된다. 다시 `show` 해서 확인해야 한다.
4. passed 필링의 내용이 바뀌면 그 필링은 pending 으로 돌아가고, 슬롯은 다시 큐에 들어간다.
   `show` 가 "이전 판정 이후 바뀐 scope" 를 알려주므로 그 scope만 다시 대조하면 된다(기존 R139 하드 차단을 대체).
5. 새 정정본이 적재되면 기존 슬롯에 자동으로 편입된다. 슬롯이 passed 였으면 pending 으로 돌아간다.

## 3-1. scope (note · biz) — 2026-10-27

report_lines 외에 주석(`note_lines`, scope `note`)과 사업의 내용(`biz_section_tables`, scope `biz`)도 같은 방식으로 검증한다.
설계·진행: `docs/plans/verification_note_biz_expansion_design_2026-10-27.md`.
- 슬롯·필링·적재 스탬프·기계 대조는 scope 별 테이블(`scope_progress`, `scope_progress_filings`, `scope_loads`, `scope_machine_checks`)이다. report 의 `progress*`·`filing_loads`·`machine_checks` 는 그대로다.
- 이슈는 한 테이블(`issues`)을 쓰고 `scope`(기본 `report`)·`table_ref`(note=table_seq, biz=table_ord)로 구분한다. 상태기계(open→fixing→fixed→closed)·역할 권한·`fixed 는 재적재 필요` 규칙은 scope 의 `scope_loads.load_seq` 기준으로 똑같이 동작한다.
- 슬롯 만들기: `scripts/vq.py admin init-scope --scope biz|note`.
- 기계 대조: `vq.py scope run|repass|audit-draw --scope biz|note`. clean 은 기계가 pass 하고 `machine.audit_pct`(기본 1%)는 audit 로 뽑아 pending 으로 남긴다.
  `scope repass`(admin)는 낡은 도구버전으로 passed·skipped 된 필링을 현재 도구로 다시 대조한다(clean 이면 유지, 아니면 pending 으로 되돌림).
  `scope audit-draw`는 추첨 도입 전에 기계가 통과시킨 필링에서 결정적 해시(접수번호)로 1%를 뽑는다(다시 돌려도 같은 필링, `--apply` 로 반영).
- 모델 러너(2026-12-05, `fin2/verification/scope_review.py`, 프롬프트 `docs/verification/verify_prompt_scope.md`): 모델 몫은 **audit·no_source·error·(DB 표가 있는) no_structure** 필링뿐이다.
  mismatch 발견은 기계가 이슈로 등록한다(`scope register-all`). 명령은 report 와 같고 `--scope biz|note` 를 붙인다:
  `claim`·`show`·`pass`·`skip`·`issue add --json-file`·`done`·`runner start|finish|model|defer`. 러너는 report 슬롯이 없을 때만 biz → note 순으로 집는다(결정: report 우선).
  scope 슬롯은 항상 full-model 이라 `runner.full_model_hours` 가 설정돼 있으면 그 시간대 안에서만 돈다(2026-12-05 현재 값이 비어 있어 시간 제한 없음). 저장되지 않은 표는 대조 대상이 아니다(결정 2026-12-05).
  `runner_runs.scope` 열이 어느 scope 슬롯의 실행인지 기록한다.
- 데몬 편입(2026-12-05): `machine_daemon.sh` 가 매 주기 `scope recheck --apply`(biz·note) → 미대조 필링이 있으면 scope 별 기계 패스(`scope run`, `VQ_SCOPE_WORKERS` 기본 3샤드) → `scope register-all --apply` 를 돌리고, 러너 자동기동 판정은 report + scope 대기 슬롯 합계를 쓴다. `scope recheck` 는 `--apply` 가 없으면 미리보기만 한다.
- 데몬에 넣지 않은 것: `scope repass`(admin 전용, 도구 버전을 올린 뒤 손으로)·`scope retriage`(보류 이슈를 남기려면 `--exclude-held` — 현재 기계가 지적하지 않아도 실제 누락일 수 있다, 2026-12-26; 다시 열린 이슈만 정리하려면 `--status reopened`, 이 상태는 admin 만 닫을 수 있어 main 에서 실행)·`scope audit-draw`(기계 패스가 새 필링에는 이미 1% 추첨을 한다).

## 4. 검증 러너 운영

실행: tmux 세션 `verify` 로 띄운다. 터미널을 닫아도 계속 돌고, 원격(tailscale ssh)에서 붙어 볼 수 있다.

```bash
tmux new-session -d -s verify -c /Users/taejin/Project/tj_finance/.claude/worktrees/camp_run 'caffeinate -i scripts/verify_runner.sh 2>&1 | tee -a logs/verify_runner/runner.out'
```

진행 화면 보기(빠져나올 때는 Ctrl-b 다음 d):

```bash
tmux attach -t verify
```

- 러너 스크립트 자신이 바뀌면 회차 사이에 스스로 재시작한다. 단 **재시작 기능이 없는 옛 버전으로 떠 있던 러너**는 한 번 수동으로 다시 띄워야 한다.
  2026-09-24 12:14 에 띄운 러너가 그랬다. `ps` 에 스크립트 경로가 상대경로로 보이면 한 번도 재실행되지 않은 것이다.

정지(현재 슬롯을 끝낸 뒤 멈춤):

```bash
touch ~/.claude/notify/STOP_VERIFY
```

재개하려면 파일을 지우고 다시 실행한다:

```bash
rm ~/.claude/notify/STOP_VERIFY
```

- **Chrome 확장이 연결되지 않으면**(세션이 요약 아래에 `[CHROME_UNAVAILABLE]` 을 적는다) 러너는 슬롯에 재시도 벌점을 주지 않고 `STOP_VERIFY` 를 만든 뒤 알림을 보내고 멈춘다(outcome `chrome_down`, 종료코드 6). 자동기동 데몬도 이 파일이 있으면 기동하지 않는다. 확장 연결을 복구한 뒤 파일을 지우고 다시 실행한다. (2026-10-26 이전에는 같은 슬롯이 `deferred` 로 분류돼 21회 되풀이됐다.)
- 매 회차 `git merge --ff-only origin/main` 을 하므로, 수정 워크트리가 push 한 코드가 자동으로 반영된다. 러너 스크립트 자신이 바뀌면 회차 사이에 스스로 재시작한다.
- 예산: 5시간 창당 `runner.slots_per_window`(기본 12), 7일 `runner.weekly_slots`(파일럿 후 설정). 값은 `verification.kv` 에 있어 코드 수정 없이 조정된다.
  **2026-09-24 파일럿 30회 실측 후 튜닝(Max x5)**: `runner.pace_mode=on`.
  - 5시간 창: 계정 사용률이 `runner.max_5h_pct`(70) 이상이면 리셋까지 대기한다.
  - 주간: 상한 = 100 − `runner.reserve_7d_pct`(40) × 남은기간비율 − `runner.safety_7d_pct`(5).
    수정·대화형 몫을 남은 기간에 비례해 보장한다.
  - `runner.slots_per_window`=60 은 안전장치로만 둔다.
  - 실측: 회당 주간 ≈0.13%p, 5h ≈1.6%p, 평균 4.6분. 근거는 설계 §11.
  **현재값(Pro 요금제, 2026-11-22 사용자가 상향)**: `runner.max_5h_pct`=93(5시간 상한), `runner.reserve_7d_pct`=0, `runner.safety_7d_pct`=10(주간 상한 = 100 − 0 − 10 = 90%), `runner.slots_per_window`=100000(슬롯 수 제한 없앰, 사용률 측정이 실패할 때의 안전장치 역할은 없어짐).
  2026-11-17 에 정했던 보수 값은 8/40/60/10 이었다(`docs/plans/pro_plan_budget_policy_2026-11-17.md`). 아래 시간대·자동기동·turn 제한은 그대로 적용 중이다.
  - `runner.full_model_hours`(예: `22-8`, 2026-12-05 현재 비어 있음=제한 없음): 설정하면 이 시간대(현지시각, 끝 시각 제외, 자정 넘김 가능) 밖에서는 full-model(sonnet) 슬롯을 실행하지 않는다.
    러너가 점유한 슬롯이 full-model이면 벌점 없이 반납(`vq.py runner defer`)하고 그 슬롯은 건너뛴다(`vq.py claim --exclude`).
    발견확인(haiku) 슬롯이 없으면 시간대가 열릴 때까지 기다린다. 값을 비우면 시간 제한이 없다. 현재 판정: `vq.py runner full-gate`.
  - 자동 기동(`machine_daemon.sh`)은 `VQ_RUNNER_AUTOSTART_HOURS`(2026-12-05 부터 기본 비어 있음=낮에도 기동, 야간만 원하면 `22-8`) 안에서, 하루 최대 `VQ_RUNNER_AUTOSTART_MAX_PER_DAY`(기본 2)회.
  - `VQ_MAX_TURNS` 기본값 120 → 60.
  회차마다 `runner_runs.usage_5h_*`/`usage_7d_*` 에 계정 사용률(%)을 시작·끝으로 남긴다. 다른 세션과 한도를 공유하므로 차이는 상한값이다. 이 값으로 파일럿 후 예산을 정한다.
- 사용량 한도 메시지가 오면 리셋 시각까지 쉰다. 이 경우 재시도 횟수는 늘지 않는다.
- 연속 3회 실패, 디스크 여유 50GB 미만, 코드 동기화 실패일 때만 텔레그램 알림을 보내고 정지한다.
- 로그: `logs/verify_runner/<날짜>/` (30일 뒤 자동 삭제).
- **모델은 슬롯마다 러너가 고른다**(2026-10-09, `vq.py runner model --slot S`): 기계 발견만 확인하는 슬롯 → `VQ_FINDING_MODEL`(기본 haiku),
  전체 대조(audit·no_source·no_structure·error)·적재 0행·fixed 재확인 슬롯 → `VQ_FULL_MODEL`(기본 sonnet). 근거: 실슬롯 A/B `docs/verification/model_parity_2026-10-09.md`.
  모델·effort 배정표는 `scripts/runner_models.json`(수정 러너와 공용, 2026-12-27 — `docs/verification/runner_cost_2026-12-27.md`). 같은 근거로 결론 없는 회차가 2번이면 그 슬롯은 보류함.
  `VQ_MODEL` 을 주면 모든 슬롯을 그 모델로 강제한다. 그 밖 옵션: `VQ_MAX_TURNS`(60, 2026-11-17 이전 120), `VQ_RUN_TIMEOUT`(2700초), `VQ_CLAUDE_ARGS`(추가 플래그).
- 규칙·검증 도구를 바꾸면 `scripts/verify_sim/`(읽기 전용 실슬롯 A/B)으로 Haiku·Sonnet 결과가 같은지 다시 확인한다.
- 탭 정리(2026-09-25 변경): 회차가 끝날 때마다 러너가 **열린 DART 탭을 전부 훑어서**, 캠페인 필링이면서 지금 점유 중인 슬롯이 아닌 탭을 AppleScript 로 닫는다(`vq.py stale-tabs`). 모델이 같은 회사의 다른 기간 공시를 비교용으로 여는 경우와 러너 재시작으로 이력을 잃는 경우에도 남지 않는다. 캠페인 대상이 아닌 공시 탭(직접 연 탭)은 건드리지 않는다. 처음 한 번 macOS 가 "터미널이 Chrome 을 제어" 권한을 물으면 허용한다.

## 4-1. 기계 대조 (2026-09-24~, 설계 `docs/plans/verification_machine_compare_design_2026-09-24.md`)

기계가 먼저 모든 pending 필링을 원문 XML 과 대조한다. clean 은 기계가 pass 하고, 나머지는 모델 러너가 발견 항목만 웹뷰로 확인한다.
clean 슬롯의 1%(`machine.audit_pct`)는 모델이 전체를 다시 대조한다.

실행: tmux 세션 `verify_machine` 로 camp_run 워크트리에서 `scripts/machine_daemon.sh` 를 상시 기동한다.
`machine_pass.run()`/`.recheck()` 의 claim 루프는 claim 할 게 없으면 스스로 끝나는 게 설계다(무한폴링으로
바꾸면 안 됨) — 그래서 데몬이 매 주기(기본 10분)마다 ① `machine recheck`(수정 배치가 `fixed` 로 넘긴
이슈를 재적재 결과로 재검증 — close/reopen) 를 한 번 돌리고, ② 미대조 pending 필링 수를 확인해 0보다
크면 워커 6개를 다시 띄우고 빌 때까지 기다린다. 재적재·데일리 신규 필링·수정 배치의 `fixed` 이슈가
쌓여도 사람이 챙길 필요가 없다(2026-09-26: `machine recheck` 가 아무도 안 돌려서 481건 방치돼 있던 것을
발견하고 데몬에 편입).

수동 보조 명령(admin, main 에서만; 데몬에 넣지 않음 — 2026-10-27): `vq.py machine repass` 는 기계 기록이 없는
passed 필링을 재대조해 clean 이면 기록만 남기고 아니면 pending 으로 강등한다. `vq.py machine restamp` 는
재적재가 passed 를 유지시킨 뒤 `machine_checks` 가 옛 적재에 머물러 status 의 `stale` 로 잡히는 필링을 현재
적재로 다시 대조해, clean 이면 기록만 현재 load_seq 로 갱신한다. restamp 는 상태를 바꾸지 않으며(강등 없음)
clean 이 아니면 건드리지 않고 `not_clean_rcepts` 로 알리기만 한다.
`vq.py machine restamp --mismatch` 는 대상이 다르다: passed 필링 중 옛 도구버전의 mismatch 기록을 재대조해 clean 이면
기록만 교체한다(2026-10-27 mc20: 기계의 원문 읽기 결함 3종이 만든 거짓 mismatch 정리). 여전히 mismatch 인 건 그대로 둔다.
mc20 은 이 외에 소수 EPS 를 `value_exact` 로 정확 비교한다(R212: `value_won` 은 반올림 정수라 기존 ±1 허용이 열 오선택·정확값 오적재를 가렸다).
`value_exact` 가 있으면 원문 값과 정확히 같아야 하고(같은 행의 다른 칸에 정확값이 있으면 열 선택 모호로 보아 통과), 없는데 원문이
소수이면 `eps_exact_missing` 발견이다. 2015+ 소수 EPS 1,409필링과 대조 표본 400필링에서 새 EPS 발견 0건이었다.

```bash
tmux new-session -d -s verify_machine -c /Users/taejin/Project/tj_finance/.claude/worktrees/camp_run 'caffeinate -i scripts/machine_daemon.sh 2>&1 | tee -a logs/machine_daemon.log'
```

재부팅하면 tmux 창이 모두 사라진다. 자동으로 다시 뜨지 않으므로 위 명령으로 한 번 켠다(`scripts/ops_status.sh` 가 실행 여부를 보여 준다).

**도구 장애를 판정으로 남기지 않는 장치(2026-12-26)**
- 원문 저장소(NAS)가 끊기면 데몬은 대조를 시작하지 않고 연결될 때까지 기다린다(`vq.py source-check`, 알림 1회). 대조 중에 끊기면 그 필링에 아무것도 기록하지 않고 멈춘다. `no_source` 는 저장소가 연결돼 있는데 파일이 없을 때만 적는다. `batch reload` 도 이 경우 `failed` 가 아니라 `deferred`(다음 reload 때 재시도)로 둔다. 공통 코드: `fin2/verification/source_files.py`.
- 코드 동기화(ff-only)가 실패하면 데몬은 종료하지 않고 그 주기만 건너뛴다. 주인 없는 `index.lock`(2분 이상, 연 프로세스 없음)은 스스로 지운다(`scripts/git_lock_lib.sh`).
- 표본(audit)으로 뽑힌 필링은 모델이 볼 때까지 표본으로 남는다. 도구 버전이 오르거나 재적재돼도 다시 추첨하지 않는다(전에는 다시 뽑아 99% 가 검토 없이 통과했고, note 표본이 0건이 됐다).
- 이슈를 닫는 재확인(`scope recheck`·`scope retriage`·`machine recheck`)은 발견 목록 전체로 비교하고, 원문을 못 읽었거나(`error`) 구조를 못 찾은(`no_structure`) 필링의 이슈는 닫지 않는다(`not_compared`).
- note 비교기(mn76)는 `value_won` 없이 **인쇄 원문(`value_raw`)으로만 저장한 칸**을 저장된 것으로 읽는다: 괄호 안에서 줄바꿈으로 끊긴 숫자(`(10,170,07\n4\n)`), 점 천단위(`538.897`), 한 칸에 인쇄한 둘째 이후 금액(`281,457\n9,595`). 읽지 않으면 저장돼 있는 금액이 `missing_row` 로 보고된다(237필링 132건, 새 발견 0). 같은 표에서만, 10만 미만은 행 라벨이 비슷할 때만 친다.
- note 비교기(mn75)는 **단위를 함께 인쇄한 소수 금액 칸**(`6,149.72원/주`, 띄어 쓴 `1,607.56 원`)을 로더(R433·R415)와 같이 반올림 정수로 읽는다. 읽지 않으면 DB 값이 `extra_row` 로 잘못 보고된다(라닉스·쿠콘 등 9개사 153건, 켬/끔 비교에서 새 발견 0).
- note 비교기(mn74)는 병합칸 잔액 행(`전기말`(colspan) `| -`, 금액 없이 대시만)을 열 머리글이 아니라 데이터 행으로 읽는다. 머리글로 읽으면 모든 열이 전기가 돼 당기 행이 `extra_row` 로 잘못 보고된다(기업은행 20190401004404 연결 표 32, 5필링 40건).
- note 비교기(mn73)는 `(전기말) 매출채권` 처럼 **괄호로 싼 기간 낱말 + 항목 이름**만 인쇄한 행을 로더(R417 `body_period_banner`, 길이 제한 포함)와 같이 블록 표지로 읽는다. `(전기말)` 아래 행은 R411(당기만)에 따라 DB 에 없는 것이 정상이다(파크시스템스 20220321001339 별도 표 48, 11필링 167건).
- note 비교기(mn68)는 스스로 한 금액으로 읽지 못해 비교에서 뺀 DB 칸(`value_raw` 묶음·단위 꼬리, 주당 행, 연도처럼 보이는 금액)도 "DB 에 있음"으로 친다. 같은 표의 그 칸이 원문 금액을 그대로 인쇄하고 있어야 하고, 10만 미만은 행 라벨도 비슷해야 한다. 주당 단가에 표 단위가 곱해진 값(26,273원 → 26,273,000)은 치지 않는다 — 틀린 값이므로 이슈로 남는다.
- 검증 러너가 꺼져 있으면 `no_fix` 반려 닫기(`withdraw-released`)를 데몬이 대신 한다.

정지(진행 중인 배치는 끝까지 돌고 정지):

```bash
touch ~/.claude/notify/STOP_MACHINE
```

재개(정지 파일 삭제 후 tmux 세션 다시 기동):

```bash
rm ~/.claude/notify/STOP_MACHINE
```

진행 확인(`기계대조:` 줄의 미대조 필링 수가 줄어든다):

```bash
cd /Users/taejin/Project/tj_finance && .venv/bin/python scripts/vq.py status
```

- 모델 게이트: `vq.py machine gate --value on` 이면 모델 러너는 기계가 끝낸 슬롯만 집는다. off 면 예전처럼 모든 pending 을 집는다.
- 필링 하나를 저장 없이 시험 대조: `vq.py machine try --rcept 20240320001504`
- 재적재된 필링은 기계 판정이 stale 이 되어 다음 워커 기동 때 다시 대조된다. 데일리 신규 필링도 같다 —
  이제 데몬이 자동으로 다시 띄우므로 사람이 챙길 필요 없다.
- 폴링 주기는 `VQ_MACHINE_POLL_S`(기본 600초), 워커 수는 `VQ_MACHINE_WORKERS`(기본 6)로 조정 가능.
- 기계 판정은 `verification.machine_checks` 에 남는다. 모델이 기계 오판을 확인하면 pass 노트에 `기계오탐:` 을 적는다. 이것을 모아 규칙을 개선한다.

## 5. 수정 워크트리 시작 절차

### 5-0. 무인 운영 (2026-12-20~, 설계 `docs/plans/verification_workflow_orchestration_2026-12-20.md`)

수정 쪽도 검증 쪽처럼 러너가 돈다. 사람이 `fixit` 에 다음 일을 입력하지 않는다. 상태는 모두 DB(`verification`)와 작업 지시서 파일에 있다.

| tmux 창 | 워크트리 | 스크립트 | 하는 일 |
|---|---|---|---|
| `fixit` | `camp_err_review` | `scripts/fix_runner.sh` | 일 하나마다 `claude -p` 1회(프롬프트 `docs/verification/fix_prompt.md`): 작업 지시서 → 답이 온 판단 배치 → 재적재가 끝난 배치 마무리 → 새 배치. 재적재는 직접 돌리지 않고 `reloading` 으로 넘긴다 |
| `fix_reload` | `camp_reload`(origin/main 고정) | `scripts/reload_worker.sh` | 푸시된 커밋으로 `batch reload` 만 한다. 한 번에 한 배치, 다른 어느 워크트리에든 재적재가 돌고 있으면 기다린다 |
| `tj_finance` | main | `scripts/ops_status.sh` | 읽기 전용 현황 한 화면(러너 마지막 회차·재적재 진행·데몬·대기 판단·지시서 큐·사용량·정지 파일) |

기동(각 창에서 한 번씩, 명령은 한 줄씩 따로 쓴다):

```bash
cd /Users/taejin/Project/tj_finance/.claude/worktrees/camp_err_review && caffeinate -i scripts/fix_runner.sh
```

```bash
cd /Users/taejin/Project/tj_finance/.claude/worktrees/camp_reload && caffeinate -i scripts/reload_worker.sh
```

```bash
scripts/ops_status.sh
```

정지(진행 중인 일을 끝낸 뒤 멈춘다. 재개는 파일을 지우고 다시 기동):

```bash
touch ~/.claude/notify/STOP_FIX
```

```bash
touch ~/.claude/notify/STOP_RELOAD
```

- **일 고르기(2026-12-26)**: 새 배치는 세 영역을 모두 본다. 순서는 본문(report) → biz → note, 같은 영역에서는 이슈가 많은 유형부터다. 유형은 러너가 정해서 세션에 넘긴다.
  다음에 무엇을 집을지는 모델 없이 `scripts/fix_runner.sh --dry-run` 으로 본다(정지 파일이 있어도 된다).
- **막힌 일 기억(2026-12-26)**: 세션이 `FIX_RESULT: blocked` 로 끝낸 일은 `logs/fix_runner/state/blocked_jobs.tsv` 에 적고 72시간(`FIX_BLOCK_HOURS`) 동안 다시 집지 않는다. 먼저 다시 시키려면 그 줄을 지운다.
  막힘은 실패로 세지 않는다. 서로 다른 일 4개가 연속으로 막히면 정지하고 알린다. 러너를 다시 켜면 연속 횟수는 0 부터 센다.
- 재적재에 실패한 필링이 있는 배치는 자동으로 닫지 않고 세션이 사유를 확인한다(`vq.py batch status <id>`).
- **작업 지시서** `logs/fix_orders/{pending,running,done,blocked}/NNNN_이름.md`(git 밖, 절대경로 공유). 머리말: `title`, `model`(생략=sonnet, `opus` 는 규칙 설계·어려운 근본 원인만), `after_batch_done: <배치 id>`(영역 무관, 상태를 확인하지 못하면 기다린다), `night_exempt: true`(데일리 장애 복구: 끊긴·마무리 배치보다 먼저 처리).
  러너만 읽고 옮긴다. 끝나면 `done/` 맨 끝에 결과 한 줄이 붙는다. 사용자 판단이 필요하면 `blocked/`.
- **자동 후속 지시서(2026-12-26)**: 세션이 막혔거나(`blocked`) 일하다 다른 결함을 찾으면 임시 폴더에 초안 `followup.md` 를 남기고, **러너가** 그것을 `NNNN_auto_{blocked,defect}.md`(머리말 `origin: auto`, `model: opus`)로 `pending/` 에 넣는다. 초안에서는 제목과 본문만 쓴다.
  하루 `FIX_AUTO_ORDERS_PER_DAY`(기본 5, `scripts/fix_lib.sh`, 사용자 결정 2026-12-27. **2027-01-01부터 임시 50**: 밀린 지시서를 소화하면 5로 되돌린다, 사용자 결정)건만 돌고, 넘으면 다음 날까지 `pending/` 에 두고 큐의 일을 계속한다. 막힌 일은 상위 모델로 **한 번만** 다시 한다: 성공하면 막힘 기록을 지우고, 또 막히면 `blocked/` 에 두고 텔레그램으로 알린다. 사용자 판단(`판단 #번호`)을 기다리는 막힘은 넘기지 않는다. 같은 일·같은 제목은 다시 만들지 않는다.
- **시간 초과된 지시서 이어받기(2027-01-01)**: 지시서(자동·사람)가 처음 2시간 제한에 끊기면(rc=124) `blocked/` 대신 `pending/` 으로 되돌리고 알리지 않는다(머리말 `resumed: 1`, 본문에 패치 경로와 확인할 것). 또 실패하면 `blocked/` + 알림. 자동 지시서의 이어받기도 하루 한도에서 1건이고, 시간 초과는 연속 실패 횟수에 계속 넣는다.
- **커밋 안 된 수정(2026-12-26)**: 세션이 끝났는데 커밋되지 않은 수정이 남으면 러너가 `logs/fix_runner/unfinished/*.patch` 로 보관하고 작업 폴더를 되돌린다(다음 일에 섞이지 않게). 되살리려면 `git apply <파일>`. 테스트 실패로 `pending` 에 돌아간 사람 지시서는 이어서 하므로 그대로 둔다. 일을 시작하기 전부터 있던 수정은 건드리지 않는다.
- **재적재 원문 경로**: `reload_worker` 는 `batch reload <id> --sd` 로 SD 카드 미러(`/Volumes/dart_data/raw_report`)에서 읽는다(파일마다 없으면 NAS 경로로 폴백). NAS 가 꺼진 2026-12-21 에 배치 421 의 36,598필링이 "XML 원문 없음"으로 실패한 일의 재발 방지다.
- **재적재 사전 승인 범위**(`CLAUDE.local.md`): scope `note`/`biz` 의 현행 파서 재추출, 대상 ≤ 20,000필링(report 는 1,000 미만)이면 묻지 않고 `reload_worker` 가 돈다. 그 밖은 `vq.py ask --category irreversible` 이고 답 `A` 가 오면 그 배치도 돈다.
- **러너 정지·알림**(텔레그램): 연속 3회 실패, 연속 4개 일 막힘, 테스트 2회 연속 실패, ff-only 실패, 디스크 50GB 미만. 진행 보고는 보내지 않는다(08:00 다이제스트가 git log 로 만든다).
- **야간**(22–08시)에도 낮과 같이 배치 수 제한 없이 돈다(사용자 결정 2027-01-01). 사용량 5시간 ≥ 93%·주간 ≥ 90% (리셋 24시간 전부터 95%) 이면 `runner budget` 이 리셋까지 기다리게 한다. 야간에 스스로 진행하는 것은 이 러너뿐이다(대화 세션은 결정이 필요하면 기다린다, 사용자 결정 2026-12-27).
- 고치는 사람이 없는 동안에도 `reloading` 인데 대기 0·fixing 0 인 배치는 러너가 모델 없이 `done` 으로 닫는다(배치 349·384·395·397·405 같은 경우).

### 5-0c. 연속성: 정지 구분·재기동·verify 전환·점검·8시 보고 (2026-12-27~, 지시서 0006)

- **정지 종류**(`scripts/ops_lib.sh`, 기록 `~/.claude/notify/ops_state/`): `user` = `auto` 로 시작하지 않는 정지 파일(`touch`, `ops_ctl.sh stop`) 또는 Ctrl-C. `auto` = 러너의 안전 정지(종료코드 1~7, 정지 파일의 `auto:`). `crash` = 실행 표시(`run_<러너>`)는 있는데 프로세스가 없음.
- **재기동**은 `crash` 만 한다. 러너 루프(fix·reload·machine)가 서로를 살피고, 러너당 1시간 3회를 넘으면 멈추고 알린다. 셋이 모두 죽었거나 재부팅했으면 아무도 살리지 않는다(5-0 의 명령으로 켠다).
- **verify 자동 전환(1회)**: 주석의 수정 대기 묶음 0, fixing 0, 재적재 중 배치 0 이면 machine 데몬이 verify 를 켜고 알린다. 보류(defer) 이슈는 따로 센다(`vq.py ops-state`). 전환 당시 있던 `STOP_VERIFY` 만 지우고, 새로 만든 것은 그대로 둔다. 다시 하려면 `ops_state/verify_switched`·`verify_armed` 를 지운다.
- verify 가 등록한 새 이슈는 따로 옮길 것 없이 `fix-queue` 에 잡혀 fix 러너가 집는다.
- **`ops_ctl.sh health`**: 정지 예약, 일이 남은 채 꺼진 러너, 2시간 넘게 마무리 안 된 배치를 `문제:` 로 적는다. **`ops_ctl.sh selftest`**: 위 동작의 모의 시험.
- **8시 보고**: 다이제스트가 부르는 `vq.py admin send-unsent` 가 하루 1회(08~12시) 따로 보낸다. 미리보기는 `vq.py ops-report`. main 폴더(`tj_finance`)의 코드로 돌므로 그 폴더가 origin/main 을 받아야 반영된다.

### 5-0b. 관제 세션과 Claude Duet (2026-12-26~)

Duet 은 러너에 직접 붙지 못하고 Remote Control 이 켜진 상시 세션에 메시지를 보낸다. 그 세션이 `tj-runner-ops` 이고, 쓸 수 있는 명령은 `scripts/ops_ctl.sh` 하나다(상태·켜기·끄기·로그·지시서).

```bash
/Users/taejin/Project/tj_finance/scripts/ops_session.sh
```

- **이 스크립트로만 띄운다**(전용 폴더 `/Users/taejin/Project/tj_ops` 와 허용 명령을 맞춰 준다). main 폴더의 설정은 `psql`·`python` 을 확인 없이 허용하고 DB 도 관리자 계정이다. 지침과 거부 목록의 원본은 `docs/verification/ops_duet/` 이고 띄울 때마다 복사된다.
- `ops_ctl.sh start` 는 정지 파일을 지우고 켜며, 이미 돌고 있으면 새로 띄우지 않는다. `stop` 은 하던 일을 끝낸 뒤 멈춘다. 프로세스를 죽이거나 다른 tmux 창에 입력하지 않는다.
- 러너 tmux 세션: `fix_runner`, `fix_reload`, `verify`, `verify_machine`.

### 5-1. 대화형으로 직접 할 때 (러너를 멈춘 상태)

1. 터미널 준비

```bash
cd /Users/taejin/Project/tj_finance/.claude/worktrees/camp_err_review
```

```bash
git fetch origin && git merge --ff-only origin/main
```

```bash
source /Users/taejin/Project/tj_finance/.venv/bin/activate
```

```bash
python scripts/vq.py whoami
```

`"role": "fix"` 가 아니면 멈추고 `.env` 의 `DATABASE_URL`(`tjf_fix@`)을 확인한다.

2. 현황 확인

```bash
python scripts/vq.py fix-queue
```

3. Claude 세션을 시작한다

```bash
claude
```

첫 프롬프트: `vq.py fix-queue 보고 답이 온 판단·진행 중 배치가 있으면 이어서, 없으면 가장 큰 error_type 묶음으로 새 배치를 만들어 진행해`

4. 세션 1회의 흐름
   1. `batch new`
   2. 원인 조사, 그리고 이슈마다 수정 워크트리 `CLAUDE.local.md` 판정표(F0~F8)로 처리(파서 수정 / no_fix / defer) 결정
   3. `PARSING_RULES.md` 에 R번호 규칙을 먼저 적는다(R0-1 안에서)
   4. 파서 수정
   5. `pytest tests/ fin2/tests/`
   6. commit, `git push origin HEAD:main`
   7. `batch set <id> --status reloading` — 재적재는 건수와 상관없이 재적재 러너(`fix_reload`)가 돌린다(사용자 결정 2026-12-27)
   8. 재적재가 끝나면 `batch mark-fixed <id>`
      - 코드로 고치지 않은 이슈는 `--exclude 1,2 --verdict no_fix|defer --note "사유"` 로 빼야 한다. 트리거는 "필링이 재적재됐는가"만 보므로, 빼지 않으면 값이 그대로여도 fixed 가 된다(batch #25 사고).
        - `no_fix`(DB 가 정답): verify 러너가 자동으로 withdraw 한다. 검증 쪽에 따로 전달할 필요 없다. 같은 셀은 다시 등록되지 않는다.
        - `defer`(DB 가 틀렸거나 판단 보류: 정합화 대기·동결·찾지 못함·사용자 판단 대기): open 으로 남지만 fix-queue·batch new 기본 수집에서 빠진다('보류' 건수, `issues --held`).
   9. `batch set <id> --status done`
   - `waiting_decision` 은 답을 기다리는 `vq.py ask` 가 있을 때만 쓴다. no_fix 결론을 낸 이슈를 `fixing` 으로 붙여 둔 채 주차하지 않는다(그 슬롯은 영원히 `has_issues` 로 남는다).
   - defer 반려·동결 이슈는 `fix-queue` 의 "보류" 줄에 건수만 나오고 `batch new` 기본 수집에서 빠진다. 목록은 `vq.py issues --type <유형> --held`, 다시 다룰 때는 `batch new --issues <id,...>`.
   - no_fix 반려는 검증 러너가 매 회차 시작할 때 `withdraw-released` 로 닫는다. 러너를 멈춰 둔 동안에는 쌓인다.
5. 배치가 끝나면 `/clear` 하거나 세션을 끝낸다. 다음 배치는 1부터 다시 한다.

## 6. 텔레그램 판단

- 묻는 것은 수정 워크트리뿐이고, `vq.py ask` 로만 묻는다. 카테고리는 `irreversible` · `policy` · `scope` · `source_ambiguity` 넷이다.
- 선택지 2~4개, 권장안, 선택지별 결과 한 줄이 필수다. 같은 key 로 대기 중인 판단이 있으면 새로 보내지 않는다.
  대기 중 판단은 최대 3건, 즉시 발송은 하루 5건까지다.
- 22–08시에는 `irreversible` 만 만들 수 있고, 발송은 08:00 다이제스트가 한다.
- 만료(기본 24시간): `irreversible` 은 절대 자동 적용하지 않는다. 나머지는 권장안이 적용된다.
  그래서 R0-1 정합화 코드 수정 승인·동결 해제·고정 목록 변경은 반드시 `irreversible` 로 묻는다.
- 폰에서 버튼을 누르면 기록된다. 메시지에 답장하면 자유 입력 답이 된다. 봇에게 `/pending` 을 보내면 대기 목록을 받는다.
- 봇은 launchd(`com.taejin.claude.decision-bot`)로 상주한다. `~/.claude/notify/link_chat.sh` 를 다시 돌릴 일이 있으면 봇을 먼저 멈춘다.
  같은 토큰으로 getUpdates 를 쓰는 곳이 둘이면 충돌한다.

## 7. 관리(main 에서)

- `python scripts/vq.py status`: 진척(본문·biz·note 나란히)·이슈·디스크
- `python scripts/vq.py admin init --era 2015+`: 새 필링과 슬롯 반영(멱등). 08:00 다이제스트가 매일 실행한다.
- `python scripts/vq.py admin audit-sample --pct 2`: passed 슬롯 표본 추출(검증자 오판 측정용)
- 2015 이전으로 확장할 때: `python scripts/vq.py admin init --era 2011-14`
- 백업: `scripts/vq_backup.sh` 가 매일 `pg_dump -n verification` 을 남긴다(최근 30개 보관).
- 스키마를 고쳤으면: 러너를 STOP 하고 → `python scripts/vq.py admin apply-schema` → 러너를 재개한다.
