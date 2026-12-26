# Runbook — 새 파서/로더 추가 시 데일리 파이프라인 편입 + 소급 백필 체크리스트

> **왜 이 문서인가.** 이 프로젝트는 보고서 파싱·DB 적재 로직을 새로 추가하거나 개선해도
> **자동으로 전부 반영되지 않는다.** 세 가지를 각각 챙겨야 빠짐이 없다:
> 1. **신규 공시(전방)** — `collect_new.py`(데일리 launchd, 18:00)에 **배선**해야 매일 자동 처리됨.
> 2. **과거 데이터(소급)** — 파서를 고쳐도 이미 DB(계층2·std_v3)에 적재된 과거분은 **자동 재파싱 안 됨** → 전수 백필 필요.
> 3. **검증** — 회귀 테스트 + 표본 대조로 값 정확성 확인.
>
> 하나라도 빠지면 "새 항목이 신규 기업엔 들어가는데 과거엔 없다" 또는 "코드는 있는데 매일
> 안 돌아 데이터가 안 쌓인다" 같은 조용한 누락이 생긴다. **새 파서/로더를 추가하는 모든 작업은
> 이 체크리스트를 따를 것.**

---

## 배경 — 데일리 파이프라인이 실제로 하는 일

`com.tjfinance.collect` (LaunchAgent, 매일 18:00) → `scripts/collect_new.py --days 3 --timeout 600
--refresh-universe`. 실행 순서(함수명):

| 단계 | 함수 | 하는 일 |
|---|---|---|
| ⓪-1 | `_sync_regulatory` | 시장조치(관리종목/상장폐지/매매정지) |
| ⓪-2 | `_sync_capital` | 자본이벤트(증자/감자/CB·BW·EB/자기주식) |
| ⓪ | `collect.refresh_universe` | 상장 유니버스 갱신(신규상장/상폐) |
| ① | `collect.discover_recent_corps(days)` | 최근 N일 정기공시 낸 기업 탐지 |
| ② | `sync_filings(force=True)` | 공시목록 동기화 |
| ③ | `run_downloads` | 원본 XML 다운로드 |
| ④ | `_standardize_with_timeout` (통과 단계) | ★2026-10-03 extract/reconcile 워커 은퇴(fact_v2 DROP 후 전 기업 실패→계층2·std_v3 스킵 사고). 대상 기업을 그대로 ④-2~④-7 로 넘긴다. 실제 파싱=④-3 `_sync_layer2_lines` |
| ④-3 | `_sync_layer2_lines` | 계층2(본문+주석) 전사 — 신규 파서 규칙이 반영되는 곳. 대상 기업=`needs_standardize_corps`(std_v3 에 없는 기간 **또는 최근 30일 내 받았는데 계층2 0행인 필링** — 2026-10-03 추가: 이미 표준화된 기간의 [기재정정]이 영영 안 실리던 갭) |
| ④-6/7 | `_sync_std_v3` · `_sync_calendar_v3` | 계층3 std_v3 + 달력정규화 |
| ④-2 | `_sync_cf_da` | 비용성격 주석의 확장항목(종업원급여·원재료 사용액) → `extended_facts_v3`. D&A 자체는 계층3(`fin2/layer3/note_da.py`)이 `note_lines` 에서 만든다 |
| ⑤ | `_verify_and_log` → `run_dq_gate` | DQ 게이트(보고서==DB 재검) |
| ⑤-1 | `_sync_biz_metrics` | 생산능력/가동률 **+ 부문·수출입 매출**(biz_metrics) |
| ⑤-2 | `_sync_order_backlog` | 수주상황(order_backlog) |
| ⑤-3 | `_sync_doc_sections` | 주주·배당·자기주식·직원·보수·출자 10테이블을 원문 섹션 표에서 구축(2026-10-05 API→문서 전환) |
| ⑥ | `_refresh_valuation_daily` | valuation_daily matview 갱신 |

### ★ 결정적 사실 두 가지

1. **④는 기존 과거 데이터를 다시 읽지 않는다.** `collect.needs_standardize_corps()` 가 고르는 기업은
   (a) std_v3 에 아직 없는 기간이 있는 기업, (b) 최근 30일 안에 받았는데 계층2 가 0행인 필링의 기업,
   (c) 재적재 표시(`layer2_reload_pending`)가 붙은 필링의 기업뿐이다. **이미 표준화된 과거 데이터는 파서를
   고쳐도 재처리되지 않는다.** 개선은 앞으로 들어올 신규 공시에만 자동 적용된다.

2. **⑤-x 로더들은 collect_new.py에 명시적으로 호출을 추가해야 돈다.**
   새 로더 모듈(`fin2/extract/*.py`, `collector/*_sync.py` 등)을 만들어도, `collect_new.py`의
   ④/⑤ 구간에 `_sync_xxx(affected)` 호출을 넣지 않으면 데일리에 **절대** 편입되지 않는다.

---

## 체크리스트 A — 데일리 파이프라인 배선 (신규 공시 전방 반영)

새 파서/로더가 매일 신규 공시에 자동 적용되게 하려면:

- [ ] **A1. 로더 함수 작성** — 멱등(rcept 또는 corp+fy 단위 delete-then-insert), corp 리스트를
      인자로 받는 형태. 개별 기업 실패는 격리(`try/except`, 로그 후 계속)해서 전체 파이프라인을
      막지 않게 한다(기존 `_sync_biz_metrics` 등과 동일 패턴).

- [ ] **A2. `collect_new.py`에 `_sync_xxx(corps)` 래퍼 추가** — **비치명적**으로 감쌀 것
      (`try/except Exception` + `logger.warning`). 실패해도 본 수집은 계속되어야 한다.

- [ ] **A3. ★ 메인 경로와 재개 경로 모두에 배선** — `main()` 의 메인 경로와 `--standardize-only` 재개 경로는
      ④·⑤ 단계를 공용 함수로 부른다. 넣는 위치에 따라 할 일이 다르다:
  - ④ 기업별 적재(계층2 등) → `_run_standardize_batches()` 안에 한 번 넣으면 두 경로에 모두 적용된다.
  - ⑤ 후처리(biz·수주·원문 섹션 등) → `_run_post_stages()` 안에 한 번 넣으면 두 경로에 모두 적용된다.
  - 그 밖의 단계(`_sync_xbrl_instance_lines`·`_sync_std_v3`·`_sync_calendar_v3`·`_refresh_valuation_daily`
    근처)는 두 경로가 **각각** 부른다 → **둘 다에 추가하지 않으면** 재개 모드에서 누락된다.

- [ ] **A4. 순서 주의(파이프라인 접점 로더)** — std_v3 값에 영향을 주는 로더는 **계층2 적재(`report_lines`·
      `note_lines`) → `_sync_std_v3` → `_sync_calendar_v3`** 순서를 지켜야 한다. 달력만 다시 돌리면 옛 std_v3
      값이 그대로 남는다.

- [ ] **A5. 이중 계상 방지** — 같은 항목을 여러 원천이 만들면(예: 현금흐름표와 비용성격 주석의 감가상각비)
      계층3 규칙에서 우선순위를 정해 하나만 쓰게 한다.

---

## 체크리스트 B — 과거 데이터 소급 백필 (retroactive)

파서를 새로 추가/개선했으면, 과거 전수에 적용하려면 **반드시 별도로** 백필을 돌려야 한다.
(자동 안 됨 — 위 ★결정적 사실 #1 참조.)

- [ ] **B1. 백필 방식 선택:**

  | 개선 대상 | 소급 백필 명령 |
  |---|---|
  | 재무제표 본문·주석 파싱(계층2) | 검증 이슈에서 나온 수정이면 `vq.py batch` 에 대상을 넣고 재적재 러너에 넘긴다. 그 밖의 전수는 `scripts/load_report_lines.py --recheck --shard a/n`(주석 포함은 `--notes`, 일부만은 `--rcept-file`). 끝나면 아래 계층3 재빌드까지 한다 |
  | 생산/매출(biz_metrics) | `scripts/collect_biz_metrics.py` / `scripts/collect_sales_metrics.py --latest --skip-existing` |
  | 수주(order_backlog) | `scripts/collect_order_backlog.py --skip-existing` |
  | 주주·배당·자기주식·직원·보수·출자(원문 섹션 10테이블) | `scripts/sync_doc_sections.py --corp <대상>` 또는 `--all`. `--all` 은 원문에 표가 없는 옛 API 행을 지우므로 먼저 승인을 받는다 |
  | 계층3(`combine.py`) 규칙 변경 — std_v3 값 자체가 바뀜 | `build_std_v3.py --corp <대상> --year-min ..` — 2026-11-17부터 같은 corp의 달력 재동기화까지 자동으로 한다(`--no-calendar`를 주면 생략, 그때는 `calendarize_corps.py`를 따로 실행). 둘 중 하나만 하면 `dq_assertions.py::calendar_orphan_cq`(ERROR) 유령행 발생 |

- [ ] **B2. `--skip-existing` 재개 안전성 확인** — 장시간 백필은 중단 후 재개가 가능해야 한다.
      DB만으로 "이미 시도함"을 구분 못 하는 경우(예: 매출표 자체가 없는 기업)는 별도 상태파일로
      추적(예: `scripts/nightly_gap_fill_backfill.py`의 Phase 3 로컬 JSON).

- [ ] **B3. DART 쿼터 유무 판단** — 로컬 파일 파싱은 쿼터와 무관하다. DART API 를 부르는 작업(공시목록·원본
      다운로드 등)은 하루 40,000콜 공유 한도라 나눠서 돌리고, 연속 `020`(사용한도초과)이면 멈추게 한다.

- [ ] **B4. 장시간 잡은 에이전트가 쪼개서 직접 실행** — 사용자에게 명령을 넘기지 않는다(사용자 결정 2026-12-27).
      샤드·기업·연도 단위로 나눠 조각마다 결과가 저장되게 하고, 중단돼도 이어갈 수 있게 한다. 수정 배치의
      재적재는 재적재 러너가 맡는다. 매일 반복할 백필은 launchd 야간 잡으로 만든다(`deploy/launchd/README.md`).

- [ ] **B5. std_v3 값을 바꾸는 백필이면 `calendar_v3` 재동기화도 같은 세트** —
      `fin2.standardize.calendar_v3.calendarize_corp_v3(session, corp)`가 corp+basis
      단위 delete-then-insert라서, std_v3만 바꾸고 그 corp의 달력을 다시 안 돌리면
      예전 std_v3 행을 가리키던 달력분기가 유령행으로 남는다(`dq_assertions.py::
      calendar_orphan_cq`, ERROR). 실측 사례(R63, `docs/PARSING_RULES.md`): std_v3
      백필(1,117개사) 직후 orphan 345건 발생 → 같은 corp 목록으로
      `calendarize_corp_v3()` 재실행해 0건으로 해소.
      **2026-11-17부터 `scripts/build_std_v3.py`가 재빌드한 corp마다 같은 트랜잭션(corp별
      savepoint)에서 달력도 다시 만든다**(`--no-calendar`로 끌 수 있음). 2026-11-16에는 수동
      재빌드(00323868·00442455) 뒤 달력을 다시 돌리지 않아 orphan 5건 ERROR가 났다.
      `build_corp()`를 직접 부르는 다른 스크립트·일회성 백필은 여전히
      `scripts/calendarize_corps.py --corp ...`를 이어서 돌려야 한다.

---

## 체크리스트 C — 검증

- [ ] **C1. 회귀 테스트 추가** — `fin2/tests/test_*.py`(실측 파일 기반, DB 비의존) 또는
      `tests/test_*.py`(합성 오라클). `python fin2/tests/test_xxx.py`, `python tests/run_all.py`.
- [ ] **C2. 표본 원문 대조** — 유명 기업 몇 곳을 DART 공시 원문과 값 대조(스케일/단위 포함).
- [ ] **C3. Gate B 무영향 확인** — note.*/합성 fact 등 non-face 추가는 face 재감사(gb_fail_a,
      line_value_diff)에 변화가 없어야 한다. `run_dq_gate` 표본 실행으로 확인.
- [ ] **C4. AppTest 무예외** — 앱에 노출한 경우 `streamlit.testing.v1.AppTest`로 렌더 확인.
- [ ] **C5. 단위/항등식 가드** — 값이 매출 대비 현실 범위인지, EBITDA=영업이익+D&A 같은 항등식이
      성립하는지 표본 확인.

---

## 요약 — 새 항목 추가 시 "3층 모두" 확인

```
① 배선(A)    : collect_new.py 메인·재개 경로 모두 + 비치명 래퍼 + (파이프라인 접점이면) 계층2→std_v3→달력 순서
② 소급(B)    : 과거 전수 백필 명령 실행(자동 아님) + 재개 안전성 + 쿼터 판단
③ 검증(C)    : 회귀 테스트 + 원문 대조 + Gate B 무영향 + 단위/항등식
```

**하나라도 빠지면 조용한 데이터 누락이 생긴다.** 특히 자주 잊는 것: **A3(두 call site)** 와
**B(소급 백필은 자동이 아님)**.

## 참고 — 실제 사례(정석 패턴)

- 주주환원·지배구조: `fin2/layer2/doc_sections.py` + `collector/doc_sections_sync.py` + collect_new ⑤-3 배선
- Phase 3(매출): `fin2/extract/sales_section.py`(→ `parse_biz_metrics`에 통합) + ⑤-1 재사용 + `scripts/collect_sales_metrics.py`
- 비용성격 주석 확장항목: `fin2/extract/expense_nature.py` + `collector/expense_nature_sync.py` + collect_new ④-2 배선
- 소급 백필 자동화: `scripts/nightly_gap_fill_backfill.py`(야간, 완료 시 자기해제)
