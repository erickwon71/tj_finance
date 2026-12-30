# 적재 → 검증 → 수정 → 재확인 무인 운영 설계 (2026-12-20)

> 상태: **승인됨(사용자 2026-12-20)·구현됨(fixit 2026-12-20: `scripts/fix_lib.sh`·`fix_runner.sh`·`reload_worker.sh`·`ops_status.sh`, `docs/verification/fix_prompt.md`, 워크트리 `camp_reload`, 기동·정지는 `WORKFLOW.md` §5-0). 전환(§5 3단계)은 R440 재적재가 끝난 뒤 사용자 1회**. §9 결정 반영. 구현은 fixit 이 R440 재적재 시작 후 작업 지시서 `logs/fix_orders/pending/0001_ops_runner_impl.md` 로 한다.
> 지킬 것: 배치 420 재적재(PID 7400, `vq.py batch reload 420`, camp_err_review), `verify_machine` 데몬,
> fixit 에 이미 넘긴 순서 **배치 420 완료 → (R439 검증·이슈 2건) → R440 계획(완료, d939fdc) → R440 구현 → 재적재**.
> 근거: `CLAUDE.md`(Pro 예산·모델·야간 규칙), `docs/verification/WORKFLOW.md`(역할·상태기계),
> camp_err_review `CLAUDE.local.md`(판정표 F0~F8, `vq.py ask` 규약), `scripts/verify_runner.sh`·`scripts/machine_daemon.sh`.
> 같은 날 14:18 에 같은 이름으로 쓴 초안(조율 세션이 `tmux send-keys` 로 fixit 에 항목을 넣는 방식)을 대체한다. 그 초안의 §8(gone 처리 원칙)·§6(답변 범위)은 아래 §7·§8 로 옮겼다.

## 1. 지금 사람이 개입하는 곳 (2026-12-20 실측)

| # | 개입 지점 | 증거 | 원인 |
|---|---|---|---|
| ① | fixit 에 **다음 할 일을 매번 입력** | fixit 화면: 사용자/조율 세션이 "재적재 진행 상황은?", "배치 420 끝나면 R440…" 를 손으로 넣음 | 수정 쪽만 대화형이다. 검증 쪽은 `verify_runner.sh`(슬롯마다 `claude -p`) + `machine_daemon.sh` 로 이미 무인 |
| ② | **1,000필링 이상 재적재 승인** | 판단 #13·#14·#16~#20: 이틀 동안 7건, **전부 A(진행)**, 대부분 "채팅에서" 답함 | `CLAUDE.local.md`: 1,000필링 이상 백필은 `irreversible` 로 묻는다 |
| ③ | **재적재 중 수정 정지** | 배치 420(15,264필링) 약 5시간 동안 fixit 은 "작업 트리를 바꾸는 코드 구현은 이 배치가 끝난 뒤" 로 대기 | 재적재가 fixit 과 같은 워크트리(camp_err_review)에서 돈다. 재적재 중 코드가 바뀌면 지연 import 가 새 코드를 읽을 수 있어 멈추는 게 맞다 |
| ④ | **끝난 배치가 안 닫힘** | `fix-queue --scope note`: 배치 349·384·395·397·405 가 `reloading` 인데 fixing 0·재적재 대기 0 | 재적재가 끝난 뒤 `mark-fixed`/`batch set done` 을 부를 세션이 없다 |
| ⑤ | 조율 세션이 fixit 화면을 읽고 대신 입력 | 14:18 초안, fixit 입력창에 제출 안 된 문장이 남아 있음 | ①의 우회책. 화면 긁기라 사람이 친 문장과 섞이고, 실패를 알 수 없다 |

검증 → 재확인 쪽은 이미 자동이다: 재적재로 `load_seq` 가 오르면 데몬이 10분마다 `machine recheck`·`scope recheck --apply` 로 `fixed` 를 `closed/reopened` 로 넘기고,
미대조 필링을 기계 대조해 `scope register-all` 로 새 이슈를 등록한다. 그래서 **바꿀 곳은 수정 쪽(①③④)과 판단 규약(②)뿐**이다.

## 2. 목표 구조

```
 데일리 파이프라인(main, launchd)  ──적재──▶  DB  ◀──대조·등록·재확인── verify_machine 데몬 (camp_run, 모델 없음)
                                              │                         └─ verify_auto 러너 (camp_run, claude -p, 자동기동)
                                              │ verification.issues / fix_batches
                                              ▼
 tmux fixit   : fix_runner.sh  (camp_err_review)  ── 배치 1개 = claude -p 1회, 코드·테스트·commit·push·mark-fixed
                    │  재적재 요청(batch 상태 reloading + 대상 등록)만 남기고 끝남
                    ▼
 tmux fix_reload : reload_worker.sh (새 워크트리 camp_reload, origin/main 고정) ── 한 번에 배치 1개 batch reload
                                              │
 tmux tj_finance : 조율 세션(main) ── 읽기 전용 상태 보기 + 사용자 대화 + 작업 지시서 작성 (DB 쓰기·fixit 입력 없음)
```

원칙
1. **모든 진행 상태는 DB(`verification` 스키마)와 작업 지시서 파일에 있다.** 세션 대화·화면은 근거가 아니다(검증 러너와 같은 원칙).
2. **수정은 fixit 에서만 한다**(사용자 결정 2026-12-20). 코드 수정·DB 쓰기·커밋은 fix_runner 가 띄운 세션만 한다.
   fix_reload 는 fixit 이 이미 push·승인한 배치를 실행만 한다(판정·코드 수정 없음, `tjf_fix` 계정).
3. 세션은 짧게: 배치 1개 = `claude -p` 1회(`CLAUDE.md` "한 세션에 한 fix 배치"). 긴 대화가 압축되며 규칙을 잃는 문제를 피한다.

## 3. 구성 요소

### 3-1. `scripts/fix_runner.sh` (tmux `fixit`, camp_err_review) — 신규
`verify_runner.sh` 의 골격(정지 파일·사용량 게이트·로그·연속 실패 정지·스스로 재시작)을 그대로 쓴다.

매 회차
1. 정지 파일 `~/.claude/notify/STOP_FIX` 가 있으면 끝낸다.
2. `git fetch && git merge --ff-only origin/main`. 실패하면(미커밋 변경 등) 알림 후 정지.
   - 2026-12-29: push 하지 못한 로컬 커밋 때문에 갈라진 경우는 러너 셸이 `origin/main` 을 병합하고 전체 테스트를 통과하면 push 한다(`fix_lib.sh publish_diverged`). 세션 권한은 그대로다. 충돌·테스트 실패·push 실패는 HEAD 를 되돌리고 정지.
   - 2026-12-31: 일의 순서 = 데일리 장애 복구 지시서(`night_exempt`) → 끊긴 배치 이어받기 → 재적재 끝난 배치 마무리 → 나머지 지시서 → 답이 온 판단 → 새 배치(`pick_job`). 마무리가 지시서 뒤에 있어 배치 549·550·553 이 밀렸다. 마무리 작업 뒤에도 그대로인 배치는 한동안 다시 잡지 않는다.
3. 사용량 게이트: 5시간 ≥ 93% 또는 주간 ≥ 90%(`verification.kv` 값, 주간 리셋 근처 완화 `WEEKLY_RELAX_STEPS` 동일)면 리셋까지 대기.
   야간(22–08)에는 **하룻밤 fix 배치 1개**만 한다(`CLAUDE.md`). 데일리 장애 복구 지시서는 예외.
4. 할 일 고르기 (위에서 처음 맞는 것):
   1. **작업 지시서** `logs/fix_orders/pending/*.md` 중 의존 조건(`after_batch_done: 420` 등)을 만족한 가장 앞 번호
   2. 답이 온 판단이 걸린 배치(`fix-queue` 의 [answered])
   3. **재적재가 끝난 배치 마무리**: 상태 `reloading` 이고 재적재 대기 0·그 배치의 재적재가 실행 중이 아님(다른 배치의 재적재는 상관없음, 2026-12-28) → `mark-fixed`·`batch set done`
      (fixing 0 건이면 모델 없이 스크립트로 `done` 처리. 이것으로 ④ 해소)
   4. 새 배치: 우선순위 `데일리 장애 > 시총 상위·DQ3 > 열린 본문 이슈 > note 남은 누락`(`CLAUDE.md`), 같은 순위 안에서는 `fix-queue` 의 가장 큰 error_type 묶음
   5. 없으면 30분 대기
5. `claude -p` 1회. 프롬프트 = `docs/verification/fix_prompt.md`(신규, `CLAUDE.local.md` 판정표를 다시 적지 않고 참조) + 고른 일.
   - 모델: 기본 **Sonnet**. 지시서에 `model: opus` 가 있을 때만 Opus(규칙 설계·어려운 근본 원인, `CLAUDE.md` 모델 정책).
   - 권한: `--permission-mode dontAsk` + 허용 목록(Edit·Write 는 워크트리 안, `git add/commit/fetch/merge --ff-only/push origin HEAD:main`, `.venv/bin/python scripts/*.py`, `pytest tests/ fin2/tests/`).
     금지: `git push --force*`, `psql`, `dropdb`, `rm -rf`, `raw_report/` 쓰기, `telegram.sh` 직접 호출(판단은 `vq.py ask` 만).
   - `VQ_FIX_MAX_TURNS`(기본 150), `VQ_FIX_TIMEOUT`(기본 2시간).
6. 세션 안에서 재적재가 필요하면 **직접 돌리지 않는다**: 100필링 미만은 바로 `batch reload`, 그 이상은 `batch add-targets` 로 대상을 넣고 상태를 `reloading` 으로 둔 채 끝낸다 → fix_reload 가 집는다. (③ 해소)
7. 회차 기록: `logs/fix_runner/<날짜>/<시각>_<일>.log`, 결과 한 줄을 `logs/fix_runner/runs.tsv` 에.
8. 정지·알림(텔레그램, 08–22 즉시 / 야간 큐): 연속 3회 실패, 테스트 2회 연속 실패, ff 실패, 디스크 50GB 미만. 진행 보고는 보내지 않는다(08:00 다이제스트가 git log 로 만든다).

### 3-2. `scripts/reload_worker.sh` (tmux `fix_reload`, 새 워크트리 `camp_reload`) — 신규
- 워크트리: `git worktree add --detach .claude/worktrees/camp_reload origin/main`. `.env` 는 camp_err_review 것을 복사(`tjf_fix`, chmod 600, git 밖). `raw_report` 연결은 다른 워크트리와 같은 방식.
- 매 5분: 실행 중인 `vq.py batch reload` 프로세스가 **어느 워크트리에든** 있으면 대기(→ PID 7400 과 겹치지 않는다).
  없으면 `reloading` 이고 재적재 대기 > 0 이며 승인 조건(§4)을 만족하는 배치 중 id 가 가장 작은 것 하나를
  `git merge --ff-only origin/main` 후 `vq.py batch reload <id>` 로 끝까지 돌린다. 끝나면 fix_runner 가 다음 회차에 마무리한다.
- `batch reload` 의 "HEAD 가 origin/main 에 있고 origin/main 을 포함" 검사(`fin2/verification/ops.py` `require_clean_pushed_head`)를 그대로 통과한다. 기록 워크트리 이름은 `camp_reload` 로 남는다.
- 정지 파일 `~/.claude/notify/STOP_RELOAD`. lease 충돌로 `deferred` 된 건은 기존처럼 다음 실행에 재시도.
- 효과: fixit 은 재적재 중에도 다음 배치의 코드를 고칠 수 있다. 재적재는 항상 push 된 커밋으로만 돈다.

### 3-3. 작업 지시서 `logs/fix_orders/` (git 밖, 모든 워크트리가 절대경로로 공유)
사용자가 fixit 에 직접 치던 지시를 파일로 남긴다. 조율 세션이나 사용자가 쓰고, fix_runner 만 읽어 처리한다.

```
logs/fix_orders/pending/0001_r440_implement.md
---
title: R440 구현 + 소급 재적재
model: opus            # 생략 시 sonnet
after_batch_done: 420  # 이 배치가 done 이 된 뒤에만
approved_reload_max: 20000   # 사용자가 미리 승인한 재적재 상한(필링 수), 없으면 §4 기본
---
docs/plans/r440_prior_caption_paragraph_2026-12-20.md 의 1~7단계를 구현한다. ...
```
처리 중이면 `running/`, 끝나면 `done/`(결과 한 줄과 커밋 해시를 파일 끝에 추가), 사용자 판단이 필요하면 `blocked/`(판단 id 기록).

### 3-4. 조율 세션 (tmux `tj_finance`, main) — 역할 축소
- 하는 일: `vq.py status`·`fix-queue` 읽기, 사용자와 대화, 작업 지시서 작성, 아침 결과 확인.
- 하지 않는 일: DB 쓰기, 코드 수정, **fixit 에 `send-keys`**(초안 방식 폐기). 초안의 `scripts/fixit_status.sh` 는 쓰지 않는다(삭제 여부는 사용자 판단).
- 모델: Sonnet 권장(규칙 질문은 지시서로 fix 쪽에 넘긴다).
- 현황 한 화면: `scripts/ops_status.sh`(신규, 읽기 전용) — fix_runner 마지막 회차, 재적재 진행(대기/완료 필링), 데몬 마지막 주기, 대기 판단, 지시서 큐, 사용량.

## 4. 판단 규약 조정 (② 해소, **사용자 결정 필요**)

지금: 1,000필링 이상 재적재는 매번 `irreversible` 로 묻는다 → 이틀 7건 모두 A.
제안: **"값만 채우거나 지우는 note/biz 재적재"는 미리 승인된 범위로 둔다.**

| 조건 (모두 만족) | 처리 |
|---|---|
| scope 가 `note` 또는 `biz` (report_lines 아님) | |
| 커밋된 R번호 규칙으로 현행 파서 재추출, 파서 외 값 보정 없음(R0-2) | |
| 대상 ≤ 20,000필링, fix_reload 에서 실행(fixit 을 막지 않음) | → **묻지 않고 진행**, 커밋 메시지·배치 노트에 대상 수·행 증감 기록 |
| 그 밖(report_lines 1,000필링 이상, 20,000 초과, 행 삭제가 표본에서 원문과 다름, 스키마 변경, 동결 해제, 대량 삭제, force-push) | 지금처럼 `irreversible` |

이 규약을 받아들이면 `CLAUDE.local.md` 의 "1,000필링 이상은 irreversible" 줄을 위 표로 바꾼다(fixit 이 규칙 문서 수정 권한이 있는 워크트리).

## 5. 이행 순서 (지금 돌고 있는 것을 멈추지 않는다)

| 단계 | 언제 | 누가 | 내용 |
|---|---|---|---|
| 0 | 지금 | 조율(이 문서) | 설계 문서만. 실행 중인 PID 7400·데몬·fixit 대화 무변경 |
| 1 | 사용자 승인 후 | fixit(현 대화형 세션, 기존 순서 뒤에) | 기존 순서 유지: 배치 420 완료 → R439 검증·이슈 2건 → R440 구현 → R440 재적재 **시작** |
| 2 | R440 재적재가 돌기 시작한 뒤 | fixit(대화형) | `camp_reload` 워크트리 생성, `reload_worker.sh`·`fix_runner.sh`·`fix_prompt.md`·`ops_status.sh` 구현, 테스트, 커밋·push. **사용자 판단 대기 없이 돌 수 있게 §4 결정이 반영된 `CLAUDE.local.md`** |
| 3 | R440 재적재 종료 후 | 사용자 1회 | fixit 대화형 세션 종료 → 같은 tmux 창에서 `fix_runner.sh` 시작, `fix_reload` tmux 시작 (명령은 구현 시 runbook 에) |
| 4 | 첫 24시간 | 자동 | 남은 reloading 배치 349·384·395·397·405 정리(④) → 큐 소진. 아침 다이제스트로 결과 확인 |

1단계의 기존 순서를 지시서 파일로 옮기지 않는다: fixit 대화 맥락이 이미 갖고 있고, 옮기는 과정에서 순서가 섞일 위험이 더 크다.

## 6. 하지 않는 것
- 검증 쪽(camp_run, 데몬, 러너) 구조 변경: 이미 무인이다.
- tmux 세션 이름 변경: `fixit`·`verify_machine`·`verify_auto`·`tj_finance` 유지, `fix_reload` 만 추가.
- 수정 세션 병렬화(fix 워크트리 2개 이상): 같은 파서 파일 충돌, 재적재 경합, Pro 예산 때문에 하지 않는다. 병렬은 "코드 수정 1 + 재적재 1"까지.
- 스키마 변경: 지시서·러너 상태를 DB 테이블로 두는 안은 스키마 변경(사용자 판단 대상)이라 파일로 시작한다.

## 7. 사람에게 남는 일
| 일 | 빈도 |
|---|---|
| `irreversible` 판단 버튼(§4 표 밖) | 주 몇 건 예상 |
| 새 방향 지시: 지시서 1개 쓰기(또는 조율 세션에 말하기) | 필요할 때 |
| 08:00 다이제스트 읽기, 러너 정지 알림 대응(Chrome·디스크·ff 실패) | 매일 / 드묾 |

## 8. 재대조 gone 처리 원칙 (초안 §8 승계)
- `scripts/recheck_note_issues_2026-12-18.py` 결과 gone(현행 기계가 더는 보고하지 않음)은 **원인이 확정되기 전까지 `no_fix` 금지**.
  예: 이슈 1038718 — DB 표 34 에 전기 표가 당기 열로 들어 있다(R411 누수 → R440 대상). gone 은 "DB 가 맞다"의 증거가 아니다.
- fix_prompt.md 에 이 원칙을 넣고, gone 묶음은 원인별 표(원인 / 건수 / 처리 규칙)를 배치 노트에 남긴다.

## 9. 사용자 결정 (2026-12-20, 모두 확정)
1. **구조 승인**: fix_runner(`claude -p` 배치당 1회) + fix_reload(재적재 전용 워크트리 `camp_reload`) + 작업 지시서 파일. 조율 세션의 fixit 입력(send-keys)은 폐기.
2. **§4 사전 승인 범위 채택, 상한 20,000필링** (note/biz, 커밋된 규칙으로 현행 파서 재추출, 값만 채우거나 지움). 표 밖은 계속 `irreversible`.
3. **구현 시점: R440 재적재 시작 후** (§5 2단계). 지시서 `logs/fix_orders/pending/0001_ops_runner_impl.md`.
4. **초안 도구 `scripts/fixit_status.sh` 삭제** (커밋된 적 없음, 2026-12-20 삭제).
