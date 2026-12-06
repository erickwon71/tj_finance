# 핸드오프 2026-12-06 — note extra_table 배치 · R2 결측 · 주석 소수 정확값

다음 세션은 이 문서의 "다음 세션 시작점"부터 읽는다. 작업 워크트리: `camp_err_review`(수정 세션). 이 문서 작성 시점에 **커밋·push 는 하지 않았다**.

---

## 다음 세션 시작점

1. **DB 스키마 변경을 소유자가 먼저 실행해야 한다.** `note_lines` 소유자가 아닌 `tjf_fix` 롤로는 실패한다(`must be owner of table note_lines`). 아래 SQL을 소유자 계정으로 실행한다(또는 `collector/db.py` 마이그레이션을 관리자 경로로 돌린다).
   ```bash
   psql "$DATABASE_URL" -c "ALTER TABLE note_lines ADD COLUMN IF NOT EXISTS value_exact NUMERIC"
   ```
   **이 컬럼이 생기기 전에는 커밋을 push 하거나 주석을 재적재하지 않는다.** 현재 워크트리의 `_NOTE_INSERT_COLS` 에 `value_exact` 가 들어 있어서, 컬럼이 없으면 주석 insert 가 실패한다.
2. 컬럼 적용 확인 후 미커밋 변경을 커밋한다(아래 "미커밋 변경" 참고). 커밋 메시지 초안은 아래에 있다.
3. **재적재 범위 결정**(사용자 판단, 되돌리기 어려움 — 아래 "결정 대기" 참고).
4. 재적재 전에 룰 문서(R414)와 색인을 추가한다.
5. 기간 블록 파서 수정(이슈 573982)은 별도 배치로 진행한다(아래 "남은 작업" 6번).

---

## 완료한 것

### A. note extra_table 194건 (batch 328, 329)

- 기계 검증(mn6/mn32)이 `extra_table` 194건을 올렸다. 원인은 **기계 표 매칭 오판**이었다.
- 샘플(20150813000556, DMS 2015H1)을 보니 DB 표가 원문에 없는 게 아니라 같은 표 번호의 원문 표가 있었다(`&cr;` 로 쪼개진 셀 때문에 겹침 비율이 낮게 나옴).
- 판정 스크립트(`docs/qa/extra_table_note_classify_2026-12-06.py`, 읽기 전용)로 194건을 확인했다.
  - 186건: 같은 source 표 번호에 있는 DB 금액이 원문 인쇄 문자열과 모두 일치 → **no_fix**(DB = 원문). 결과는 `docs/qa/extra_table_note_value_check_2026-12-06.tsv`.
  - 8건: DB 금액이 원문과 다름 또는 판정 불가 → **defer**(보류).
- 배치 328: `done`. 재적재 대상 72건은 코드 변경이 없어서 재적재하지 않는다(정리 완료).
- 배치 329: `abandoned`. 보류 8건은 `vq.py issues --type extra_table --scope note --held` 에 보인다.
- no_fix 186건(+ 기존 3건) = verify 러너가 자동 withdraw 할 대기 상태.

보류 8건 목록과 원인:

| issue_id | rcept | 원인 |
|---|---|---|
| 259832 | 20180402005428 (consolidated 112) | 체결가 소수 `6928.76` → DB `6929` (반올림) |
| 259841 | 20180402005428 (separate 95) | 같은 원인 |
| 573982 | 20160513005473 (separate 8) | 기간 블록 오독 (아래 B) |
| 574260 | 20161129000448 (consolidated 35) | 깨진 콤마 `581,40` → 58,140,000 |
| 574261 | 20161129000448 (separate 33) | 같은 원인 |
| 574909 | 20181113000047 (separate 25) | 깨진 콤마 `32,75` → 3,275,000 |
| 577753 | 20240514001079 (separate 47) | 깨진 콤마 `185,76` → 18,576,000 |
| 578205 | 20251114002476 (separate 49) | 미수수익·리스부채 값 불일치(원인 미확정) |

### B. 573982 는 "원문 XML 손상"이 아니었다

- 이 필링은 본문 XML이 없고 `xbrl_zip` 만 있다. 로더(`fin2/verification/ops.py` `_reload_rcept`)는 이미 `viewer_xml_path`(`20160513005473.viewer.xml`)를 원문으로 쓴다.
- 앞서 "손상"으로 본 것은 zip 경로를 XML로 파싱한 오판이었다.
- 웹뷰 XML로 보면 별도 주석 표 8의 원문은 `당1분기말`(파생상품부채 `-`) 블록과 `전기말`(44,999) 블록으로 나뉘어 있다.
- DB에는 전기말 값 44,999,000 이 `당1분기말` 라벨 아래로 들어가 있다. **표 안의 기간 블록 헤더를 잘못 읽는 파서 문제**다. 미해결.

### C. R2 결측 규칙 (사용자 결정: "결측 처리")

- 원칙: 3자리 그룹이 깨진 콤마 금액(`581,40`, `92,31386,801`, `1,074,7100`)은 금액으로 읽지 않는다. 값 NULL, 원문 문자열은 `value_raw`.
- 코드: `parser/common/amount_normalizer.py` — `_R2_MALFORMED_COMMA_NULL` 스위치, `_GROUPED_INT_RE`.
- 테스트: `tests/test_r2_malformed_comma_null.py` (10건 통과). 금액 관련 테스트 125건 통과.
- 전체 테스트: 2,984건 통과(이 변경 **이전** 기준). 주석 emit 변경 후에는 주석·소수 EPS 관련 235건만 통과 확인.
- 아직 룰 문서에 없다. **R414 로 `docs/rules/10_layer2_parse.md` 에 적고 `docs/PARSING_RULES.md` 색인에 한 줄 추가**해야 한다(규칙 문서는 main 과 camp_err_review 워크트리에서만 수정).

### D. 주석 소수 정확값 (사용자 결정: "소수는 소수 값으로 저장")

- `collector/db.py`: 마이그레이션 `2026_12_note_lines_value_exact` 추가 (`ALTER TABLE note_lines ADD COLUMN IF NOT EXISTS value_exact NUMERIC`).
- `fin2/extract/report_lines.py`:
  - 주석 emit 에서 `parse_amount_decimal` 로 정확값을 구하고, `value_won` 은 기존과 같은 반올림, `value_exact` 는 `fractional_or_none(exact)`.
  - `_NOTE_INSERT_COLS` 에 `value_exact` 추가.
- 이 변경은 **컬럼 적용 전에는 주석 적재를 깨뜨린다**(A 항목의 주의 참고).

---

## 미커밋 변경 (워크트리 `camp_err_review`)

```
M collector/db.py                          # value_exact 마이그레이션
M fin2/extract/report_lines.py             # 주석 value_exact emit + insert 컬럼
M parser/common/amount_normalizer.py       # R2 결측 스위치
?? tests/test_r2_malformed_comma_null.py   # R2 결측 회귀 테스트
?? docs/qa/malformed_comma_scan_2015plus_2026-12-06.tsv   # 2015+ 깨진 콤마 스캔 결과(20,723필링, 셀 95,455)
?? docs/qa/malformed_comma_scan_2026-12-06.py              # 위 스캔 스크립트(읽기 전용)
?? docs/qa/extra_table_note_value_check_2026-12-06.tsv     # extra_table 194건 값 대조 결과
?? docs/qa/extra_table_note_classify_2026-12-06.py         # 위 대조 스크립트
?? docs/qa/handoff_2026-12-06_extra_table_r2_note_decimal.md  # 이 문서
```

커밋 메시지 초안(커밋 전 확인 후 사용):

```
fix(layer2): R2 malformed comma cells are NULL; note decimals keep value_exact (batch 328/329)

- parse_amount: a comma-broken amount cell ('581,40') is not read as a number (R2 결측, user decision 2026-12-06)
- note_lines.value_exact NUMERIC added (migration 2026_12_note_lines_value_exact); note decimals keep exact value (R212 style)
- batch 328: extra_table note 194 -> 186 no_fix (DB = printed), 8 held (defer)
- batch 329: abandoned (holds recorded)
- scan: 20,723 filings (2015+) with comma-broken amount cells, 95,455 cells (docs/qa/malformed_comma_scan_2015plus_2026-12-06.tsv)
```

---

## 결정 대기 (사용자 판단)

1. **재적재 범위**
   - 2015년 이후 20,723필링 전수 재적재 (1,000필링 이상 → 되돌리기 어려움, 재적재 전 확인 필요).
   - 보류 8건만 먼저 재적재.
   - 지금은 보류하고 컬럼 추가·기간 블록 수정 뒤 다시 결정.
2. **2014년 필링(XML 6,987건)**: 사용자가 2026-12-06 에 **R0-2 경계를 2015+ → 2014+ 로 옮겼다**(2014+ report_lines 검증 완료, biz·note 진행 중). `CLAUDE.local.md` 판정표 F4-b·F7-b·defer·백필 스캔 범위와 `docs/PARSING_RULES.md` 원칙 표·이행 상태를 갱신했다(`as_printed.py` 는 연도 게이트가 없어 코드 변경 없음). 위 깨진 콤마 스캔(20,723필링)은 2015+ 만이라 **2014 스캔이 아직 남아 있다** — 재적재 범위를 정하기 전에 먼저 돌린다.
3. 2014+ biz·note 캠페인(2026-12-05, 저장된 표만 대조)과 R2 NULL·`value_exact` 는 같은 파서 경로를 지난다. 재적재 때 note 이슈(scope=note)의 2014 건도 대상에 넣는다.

---

## 남은 작업 (순서)

1. [소유자] `note_lines.value_exact` 컬럼 추가 SQL 실행 (위 시작점 1).
2. 컬럼 적용 확인 후 `pytest -q tests/ fin2/tests/` 전체 재실행(주석 emit 변경 반영).
2-b. 2014 필링 6,987건 깨진 콤마 스캔(`docs/qa/malformed_comma_scan_2026-12-06.py`, 입력 목록에 2014 추가, 읽기 전용).
3. 커밋 → `git merge --ff-only origin/main` 확인 → `git push origin HEAD:main`.
4. R414 룰 작성(`docs/rules/10_layer2_parse.md`) + `docs/PARSING_RULES.md` 색인 한 줄 + 코드·테스트 링크.
5. 재적재 범위 결정 후 `vq.py batch new` / `vq.py batch reload <id>` 로 실행. 체결가 2필링(259832, 259841)과 깨진 콤마 5필링(574260, 574261, 574909, 577753)이 1차 대상이다. 건수가 1,000 이상이면 `vq.py ask --category irreversible` 로 먼저 묻는다.
6. 기간 블록 파서 수정(573982, `당1분기말`/`전기말` 블록) 별도 배치. 파서 수정 뒤 `docs/runbook_new_parser_pipeline_integration.md` 체크리스트(데일리 두 call site, 소급 백필, 검증)를 따른다.
7. 578205 (미수수익·리스부채 불일치) 원인 확인.
8. 보류 8건 중 extra_table 이 아닌 원인이 확인되면 해당 error_type 으로 옮긴다.

---

## 참고 파일 (scratchpad 는 세션 종료 시 지워질 수 있음 — 필요한 것은 docs/qa 에 복사해 둠)

- 판정 원자료: `/private/tmp/claude-501/s/056620585042/scratchpad/extra_table_open.tsv`, `extra_table_db_rows.tsv`, `extra_table_classified.tsv`
- 전수 XML 목록: `/private/tmp/claude-501/s/056620585042/scratchpad/xml_2015plus.tsv`
- 주의: 백그라운드 스캔은 완료 후 종료된 상태다. 재실행이 필요하면 `docs/qa/malformed_comma_scan_2026-12-06.py` 를 `SP` 환경변수와 함께 실행한다(입력 목록 `xml_2015plus.tsv` 는 scratchpad 에 있다).

## 관련 메모리

- `project-2014-r0-2-boundary-user-declares` — 2014 경계는 사용자가 선언(2026-12-06 선언 완료, 2014+ 로 이동)
- `biz-note-2014plus-campaign-2026-12-05` — 2014+ biz·note 캠페인
- `feedback-root-cause-over-easy-path` — 근본 해결 우선
- `feedback-layer2-printed-only-r0-2` — 계층2 는 인쇄값만

---

## 진행 결과 (2026-12-06 저녁, 같은 세션)

- 소유자가 `note_lines.value_exact` 추가, 마이그레이션 `2026_12_verification_scope_hash_note_value_exact` 적용(note 해시에 `value_exact`).
- 전체 pytest 2,984건 통과 → R414(깨진 콤마 NULL)·R415(주석 value_exact) 규칙 문서·색인 추가 → 커밋 37b562e, `origin/main` push 완료.
- 2014 깨진 콤마 스캔: 1,312필링·5,921칸(`malformed_comma_scan_2014_2026-12-06.tsv`).
- batch 330(보류 6건, 대상 rcept 4건) 재적재: 체결가 259832·259841 `fixed`(DB `value_exact` 6928.76 등). 깨진 콤마 4건(574260·574261·574909·577753)은 잘못된 값(58,140,000 등)이 DB에서 사라졌고 해당 셀은 현재 적재되지 않아(R411 당기만 범위로 보임) 검증기 재확인 대기(open).
- 남음: 전수 재적재 범위 결정(2015+ 20,723 + 2014 1,312필링, `irreversible`), 573982 기간 블록 파서, 578205 원인.

### 추가 (같은 날 저녁, batch 331)

- batch 330 이후 깨진 콤마 4건이 `open` 이던 원인: ① `_emit_note_lines` 가 값이 없는 칸은 행을 만들지 않아 R414 NULL 이 행째 사라짐(원문 유실), ② 한 줄짜리 표에서는 깨진 콤마 칸이 값 열로 인정되지 않아 라벨에 흡수됨(`운용수익>185,76`, 577753).
- 수정: `is_malformed_comma_amount_cell`(R290·R291 처럼 읽을 수 없는 칸으로 행 유지 · 라벨 영역 폭 판정에서 값 열로 인정). 커밋 2e9f911·f4e3369, 테스트 2,985건 통과.
- 재적재 확인: `581,40`(2행)·`32,75`(2행)·`185,76`(1행) 모두 값 NULL, `value_raw`=원문. 4건 fixed.
- 남음: 전수 재적재 범위(2015+ 20,723 + 2014 1,312필링) 결정 — 이번 보강으로 대상 셀이 "NULL 로 사라짐"이 아니라 "NULL + value_raw 로 남음"으로 바뀌었으므로 전수 재적재 때 행 수가 늘어난다(95,455+5,921칸). 573982·578205 미해결.

### 전수 재적재 결과 (batch 331 add-targets, 2026-12-06 저녁, 4샤드)

- 대상 21,584필링(깨진 콤마 스캔 2015+ 20,723 + 2014 1,312 합집합; 스캔 목록에 FY2006~2013 필링 49건 포함) → **done 20,436 / failed 1,148**.
- failed 1,148 전부 "주석 추출 0행 — 기존 적재를 지우지 않고 중단" 이고 **기존 `note_lines` 도 0행**이라 데이터 변화 없음(안전장치). FY2014 880건(2014 대상의 67%)이 여기 해당 — 2014 필링의 주석 미적재 자체가 별도 갭이다(이번 변경과 무관, 필요하면 별도 조사).
- FY2013 이전 필링은 전부 failed(0행)이라 R0-2 이행 전 연도의 적재는 건드리지 않았다.
- 재적재 후 `note_lines` 에서 값 NULL + 깨진 콤마 `value_raw` 행 8,494건.
- 남음: 573982(기간 블록 파서), 578205(원인), 본문 경로 깨진 콤마 점검, FY2014 주석 미적재 갭 조사.

### FY2014 주석 미적재 갭 조사 (2026-12-06 밤, 읽기 전용)

- 측정(is_final, 사업·분기·반기보고서): `note_lines` 가 있는 필링 — FY2014 FY 1,491/1,605, **H1 5/1,505 · Q1 1/1,497 · Q3 1/1,517**. FY2015 이후는 96%+, FY2013 이전은 0%(2010~2013 합계 6/22,790). 즉 **2014 년에 접수한 분기·반기 약 4,500필링 + 2013 이전 전부**가 주석 0행.
- 원인: `parser/xml/section_detector.py::assign_note_tables_with_titles` 는 `<SECTION-n><TITLE>` 이 주석 섹션(`SEC_CONSOL_NOTE`·`SEC_SEP_NOTE`)으로 분류돼야 표를 싣는다. 2014 접수 구서식 문서는 `XI. 재무제표 등` 한 섹션 안에 재무제표·주석이 `<P>` 단락으로 이어지고 `연결재무제표에 대한 주석`/`별도재무제표에 대한 주석` 이 TITLE 이 아니라 P·SPAN 텍스트다. 그래서 `{}` 가 반환돼 0행(비트컴퓨터 20140515000362: 문서에 주석 표 약 700개가 있으나 0행).
- 표본 120건(2014 Q1·H1·Q3, 주석 0행): 101건(84%)은 위 텍스트 마커가 있고 TITLE 로는 없음, 19건(16%)은 마커 자체가 없다(다른 표기 — 별도 조사).
- 본문 BS/IS/CF 는 구서식 경로(R403 `is_legacy_note_marker`)로 이미 읽힌다 — 같은 마커 판정을 주석 구간 시작에 재사용하는 것이 자연스러운 수정 방향.
- 2026-11-22 2014 재적재 기록("2014 에는 note_lines 가 아예 없었으므로 첫 적재")은 FY 만 적재된 것과 부합한다.

### R416 재적재 결과 (2014 Q1·H1·Q3 주석, batch 331 재사용, 2026-12-06 밤)

- 코드 `b5a3072` (R416, `fin2/extract/legacy_notes.py`). 대상: 2014 분기·반기 중 주석 0행이고 XML 있는 4,772필링 → **done 3,493 / failed 1,279**. failed 는 문서에 주석이 없어 "추출 0행" 안전장치로 중단(기존 note_lines 도 0행이라 변화 없음, `failed_with_existing_notes`=0).
- 신규 `note_lines` 3,220,456행(연결 1,326,131행·1,772필링 / 별도 1,894,325행·3,172필링), 값 NULL 10.1%.
- FY2014 주석 보유 필링: FY 1,491/1,605 · H1 1,050/1,505 · Q1 1,116/1,497 · Q3 1,126/1,517 (재적재 전 H1 5·Q1 1·Q3 1).
- 남은 0행 중 일부는 맨 `* 주석` 표기(R416 에서 구간을 열지 않음, 표본 3%) — 필요하면 직전 본문 basis 로 귀속하는 후속 규칙을 검토.
- 남음: 573982(기간 블록 파서), 578205(원인), 본문 경로 깨진 콤마 점검, 2014 주석 검증 슬롯·note 기계대조에 신규 행 반영 확인.
