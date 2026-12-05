# 계획 — 2014+ 사업의 내용(biz)·주석(note) 부분 검증 캠페인 준비 (2026-12-05)

> 상태: **계획 초안 — 실행 전.** 사용자가 검토한 뒤 별도로 요청할 때 시작한다.
> 선례·기반: `verification_note_biz_expansion_design_2026-10-27.md`(P1~P4 완료), `docs/verification/WORKFLOW.md` §3-1·§4·§4-1.
> 결정(2026-10-27, 그대로 유효): scope 별 별도 progress · biz 먼저 · 쿼터가 모자라면 report_lines 우선 · 숫자 표만(서술문 제외) · verify/fix 워크트리 분리.

## 0. 한 줄 요약

report_lines 와 같은 규칙(기계 대조 → clean 은 기계 pass, 불일치만 모델이 웹뷰로 확인, clean 의 1% 는 모델이 전체 재대조, 이슈 → fix 큐 → 재적재 → recheck)을
biz·note 에 **2014+ 전체**로 돌릴 수 있게 만든다. 기계·이슈·fix 쪽은 이미 있고, **빠진 것은 ①2014 슬롯의 기계 대조, ②낡은 도구버전 재대조, ③모델 러너의 scope 지원, ④데몬 편입** 이다.

## 1. 현재 상태 (2026-12-05 실측)

report_lines(참고): 2014 슬롯 6,109(passed 6,066 · blocked 42 · has_issues 1), 2015+ 97,162(passed 96,609 · blocked 553) — 캠페인 사실상 끝.

| scope | 구간 | 필링 상태 | 기계 기록 없음 | 낡은 도구버전 기록 | 비고 |
|---|---|---|---|---|---|
| biz | 2014 | pending 7,061 | **7,061** | — | 슬롯 6,067 pending, 기계 미실행 |
| biz | 2015+ | passed 84,745 · pending 19,342 · skipped 1,984 | 61 | passed 중 19,876 이 mb1/mb2 | 현재 도구 mb5. 불일치 18 |
| note | 2014 | pending 7,061 | **7,061** | — | 슬롯 6,067 pending, 기계 미실행 |
| note | 2015+ | passed 6,420 · has_issues 2,521 · pending 96,766 · skipped 367 | 52 | **거의 전부**(mn6~mn21 혼재) | 현재 도구 mn32. pending 중 mismatch 기록 11,204 |

- 이슈: biz 41,311 전부 closed. note 402,585 중 closed 397,201 · reopened 5,198 · open 186.
- 슬롯 pass 는 "기계 clean → 필링 passed → 슬롯 passed" 로만 일어난다. note 슬롯이 5,515 만 passed 인 것은 **도구버전이 mn32 로 올라 기존 기록이 stale 이라 재대조 대기** 중이어서다(mismatch 가 많아서가 아니다).
- 러너·claim·show·pass·recheck(모델 쪽)는 **report 전용**이다: `ops.claim` 에 scope 인자 없음, `verify_prompt.md` 는 재무제표 표 기준, `machine_pass_scope` 모듈 머리말도 "model audit sample not yet(P5)" 로 적혀 있다.
- 데몬(`scripts/machine_daemon.sh`)은 scope 를 모른다. 지금 scope 기계 패스는 `vq.py scope run` 을 손으로 돌려야 한다.
- 비활성(상폐) 기업 제외 규칙은 report 와 같게 적용해야 한다(`init_era` 방식, 2026-12-05).

## 2. 준비 작업 (순서·의존)

| 단계 | 내용 | 변경 대상 | 모델 쿼터 | 되돌리기 |
|---|---|---|---|---|
| S0 | 2014 슬롯 보정: 비활성 기업 blocked 처리(`init_era` 규칙), 2014 필링 누락 여부 확인(슬롯 6,067 vs 필링 7,061) | DB(scope_progress) | 없음 | 쉬움 |
| S1 | **기계 패스** `vq.py scope run --scope biz|note`(6샤드). 2014 전체 + 낡은 도구버전 전부 재대조. note 약 10만 필링(이전 실적: 약 5시간/샤드 6개) | DB(scope_machine_checks, 필링·슬롯 상태) | 없음 | 쉬움(재대조 가능) |
| S2 | 신규 불일치 → `scope register-all --apply`(note 는 기계 오탐 정리 `scope retriage` 먼저), biz 는 기계가 직접 등록 | issues | 없음 | withdraw 가능 |
| S3 | 이슈 정리: 이슈를 원인별로 batch → 파서 수정 → 재적재(note 는 `_reload_note`, biz 는 `_reload_biz`) → `scope recheck`. 2014 는 R0-2 경계 미이행이라도 defer 하지 않고 재적재(메모리 `project-2014-r0-2-boundary-user-declares`) | fix 워크트리 | 큐 세션 | — |
| S4 ✅(2026-12-05 구현, 미커밋) | **모델 러너 scope 지원(P5)**: ①`vq.py claim --scope`·`show`·`pass`·`issue add`·`recheck` 가 scope 를 앎 ②`verify_prompt.md` 에 표 단위 판정표(biz=grid, note=표 그룹) 추가 — 별도 부록 파일 권장 ③`runner.model_for` 로 scope 슬롯 모델 선택(발견확인=haiku, 1% audit·no_source·no_structure·error=sonnet) ④`machine_pass_scope` 에 audit 표본(`machine.audit_pct`, clean 의 1%) ⑤`verify_sim` A/B(haiku·sonnet 일치 확인) | camp_run 코드·프롬프트 | 파일럿 소량 | 쉬움(코드) |
| S5 ✅(2026-12-05 구현, 미커밋) | **데몬 편입**: `machine_daemon.sh` 가 매 주기 `scope run`·`scope recheck`(biz·note)도 돌리고, 모델 대기 슬롯 수에 scope 슬롯을 포함(러너 자동기동 판정) | scripts, camp_run | 없음 | 쉬움 |
| S6 | 문서·테스트: `WORKFLOW.md` §3-1 갱신, scope 러너 회귀 테스트(점유·pass·audit·재확인), 신규 오류유형 판정표 | docs, tests | 없음 | — |
| S7 | 가동: STOP 파일로 러너 정지 → 코드 반영 → 파일럿(biz 2014 슬롯 30개) → 쿼터 확인 후 본가동 | — | 파일럿 후 | — |

권장 순서: S0 → S1(바로 가능, 쿼터 무관) → S2 → S4~S6(S1 이 도는 동안 개발) → S3 병행 → S7.
biz 먼저(결정 2). S1·S2 는 모델을 쓰지 않아 지금 바로 시작할 수 있다.

## 3. 쿼터·운영 정책 적용

- 큐 작업 전 `claude-dashboard check-usage` 확인. 5h ≥ 93% 또는 주간 ≥ 90% 면 모델 단계는 미룬다(기계 단계는 무관).
- 모델 확인은 report_lines 대기분 뒤(결정 3). report_lines 는 현재 대기 슬롯이 사실상 없어 병목이 아니다.
- 러너 시간대(`full_model_hours` 22-8)·자동기동 상한(하루 2회)은 그대로 쓴다.
- fix 세션: 기본 Sonnet, 한 세션에 한 batch.

## 4. 위험·주의

- 스키마 변경은 이번 계획에 없다(P2 에서 끝남). S4 가 `schema.sql` 을 건드려야 한다면 그때 별도 확인.
- note 이슈 reopened 5,198 건: 전부 재조사 대상이다. 같은 원인이 반복 reopen 되면 recheck 오판부터 의심(WORKFLOW §2).
- 새 scope 를 더하면 기존 report 조회에 scope 필터가 빠진 곳이 생긴다(6e0100d 사고). S4·S5 마다 report 쪽 쿼리를 전수 점검하고 회귀 테스트를 둔다.
- `tmux kill-session` 은 자식 워커를 안 죽인다 — 재시작 전 `ps` 확인, 종료는 PID 지정.
- 2014 기계 패스는 파서 변경이 아니므로 `runbook_new_parser_pipeline_integration.md` 의 두 call site 배선은 해당 없음. 단 S3 의 파서 수정은 해당.
- 원문 경로는 SD 미러 우선(NAS 는 필링당 0.4초).

## 5-0. 사용자 결정 (2026-12-05, 반영됨)

1. 범위: **biz·note 동시 가동**.
2. 저장되지 않은 숫자 표: **이번 캠페인은 저장된 표만 검증**. 미적재 표 활용·적재는 별도 트랙(`docs/known_gaps_db_coverage.md` TODO 에 등록).
3. audit 비율: **report 와 같은 1% 유지**.
4. 기계대조: 준비되는 대로 즉시 시작, 낡은 도구버전 재대조(`scope repass`, 2026-12-05 추가)도 함께. 17:20 가동.

## 5. (이전) 사용자 결정이 필요한 것 — 위 5-0 으로 답함

1. **범위 확정**: 2014+ 에서 biz 와 note 를 동시에 가동할지, biz 의 2014 를 먼저 끝내고 note 로 갈지.
2. **저장되지 않은 숫자 표(biz 의 62%)**: 검증 대상에 넣을지(기존 미결). 지금은 "저장된 표"만 대조한다. 넣으려면 `missing_table` 기준(숫자 셀 수·소제목)을 정해야 하고 파서 확장이 따라온다.
3. **audit 비율**: clean 슬롯 1% 를 note·biz 에도 그대로 쓸지(report 와 동일 권장). note 는 약 10만 필링이라 1% = 약 1천 슬롯 → 모델 쿼터가 크다. 0.3% 로 낮추거나 연도별 층화 표본을 쓸 수도 있다.
4. **S1 가동 시점**: 기계 패스는 6워커 × 약 5시간이라 디스크·CPU 를 쓴다. 지금 시작할지, 22:00 이후에 할지.

## 6. 성공 기준

- 2014+ biz·note 모든 슬롯이 passed/blocked/skipped(사유 기록) 중 하나이고, `scope status` 의 pending 이 0 에 수렴한다(새 데일리 필링 제외).
- 모든 clean 기록의 `tool_version` 이 현재 도구(biz mb5 · note mn32)이거나, 이후 도구 변경이 없음을 확인했다.
- open/reopened 이슈 0 또는 사유가 기록된 defer 뿐.
- 데몬이 재적재·신규 필링을 사람 개입 없이 다시 대조한다.
