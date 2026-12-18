# 인계: note 큐 — R432 구서식 주석 구간 (2026-12-18 저녁)

앞 인계(`handoff_2026-12-18_note_queue_long_tail.md`)의 시작 순서·함정은 그대로 유효하다. 이 문서는 그 뒤에 한 일과 다음 일만 적는다.

## 이번 세션에서 한 일 (커밋 `1167122`, main push 완료)
- **R432** `parser/xml/dart_xml_parser.py` (`_R432_LEGACY_NOTE_HEADING`, `_LEGACY_NOTE_HEADING`, `_note_section_starts`): 문서에 `주석` 제목 SECTION 이 하나도 없으면, `…재무제표에 대한 주석` 만 담은 `<P>`/`<SPAN>` 이 주석 구간을 연다. 원인: 2014 구서식은 `XI. 재무제표 등` 안에 주석이 있어 구간이 안 잡혀 R296/R304/R427(줄 묶음 칸 분리)이 꺼져 있었다(플레이위드 20140527000071 표 28). 규칙 `docs/rules/10_layer2_parse.md` R432, 색인 `PARSING_RULES.md`, 테스트 `tests/test_r432_legacy_note_heading_region.py`, 전체 3146 통과.
- **배치 405**(4필링 재적재): fixed 81 · defer 4(1038689·1038693·1038695·1038696, 원인 다름). 플레이위드 현행 기계 발견 123→12.
- **배치 406**(2014 백필): 2014 접수 5,951필링 중 구간이 새로 잡히는 2,007, 그중 스캔된 1,557에서 나아지는 245필링 재적재(실패 0), 이슈 5건 fixed. 늘어난 1필링 `20141127000528`(1→2)은 재적재에서 뺐다.
- 도구 추가: `scripts/scan_legacy_note_heading_2026-12-18.py`(구간 새로 잡히는 필링 목록), `scripts/machine_note_one_filing_2026-12-18.py`(한 필링에 현행 기계 실행). 기존 `scan_note_fresh_vs_db_*`, `recheck_note_issues_*` 와 함께 쓴다.

## 남은 note 큐 (`python scripts/vq.py fix-queue --scope note`)
- missing_row 약 1,750 · extra_table 417 · extra_row 409 · value_mismatch 11 · 보류 missing_row 약 590.
- 열린 이슈는 현행 기계 재대조에서 전부 아직 보고되는 것들이다(새로 gone 된 것 0). 큰 묶음은 없고 회사별 긴 꼬리.

## 다음 세션에서 할 일
1. 시작: `python scripts/vq.py whoami` → `fix-queue --scope note` → 사용량 확인.
2. **배치 405 의 같은 필링에 남은 extra_row 35 · value_mismatch 3**(플레이위드 등 4필링)을 재대조한다. 재적재로 풀렸을 수 있다 → gone 이면 no_fix/fixed 배치로 정리.
3. **`20141127000528`** 이 R432 로 발견 1→2 가 된 이유를 본다(구간이 잡히며 새 행이 생겼는지, 오분할인지). 오분할이면 R432 보정.
4. **2013 이전 구서식 필링**은 같은 원인인지 스캔하지 않았다: `scan_legacy_note_heading_2026-12-18.py 2013 2014 OUT` 등 연도별로 돌리고 → `scan_note_fresh_vs_db` 로 나아지는 곳만 가린다. 1,000필링 이상이면 재적재 전에 `vq.py ask --category irreversible`.
5. 구간이 안 잡히는 변형: 프리엠스 20140515000436(주석 제목 모양 다름, 헤딩 문단 없음). 2014 스캔에서 경로 없음/읽기 실패로 빠진 약 450필링(2,007 중 1,557 만 스캔)도 원인 확인.
6. 구간은 잡히는데 발견 수가 그대로인 필링(이원컴포텍 20141128001509 11건·유라테크 20141201000742·신화인터텍 20141128001109·프리엠스 20141114000067·제이씨현시스템 20141128001339)은 R432 와 다른 원인이다 → 필링 1개로 DB 표 vs 원문 표 직접 비교(앞 인계 3번 절차).
7. 앞 인계의 미해결 모양(컴투스 표 21 리스부채·이마트 등 value_mismatch 39건·해성옵틱스 표 44·네패스 표 36·모헨즈 표 20)도 남아 있다.

## 함정 (새로 알게 된 것)
- `recheck_note_issues_2026-12-18.py` 의 `gone` 에는 **이미 no_fix 반려된(검증 withdraw 대기, status 는 open) 이슈**가 섞여 있다(이번에 gone 1.8만 vs 미배정 gone 0). 새로 처리할 대상은 `vq.py issues --type <유형> --scope note` 의 미배정 목록과의 교집합으로 본다.
- recheck 는 같은 키(basis·표·열·라벨·원문값)를 한 번만 세어 이슈 수가 1~2건 적게 나올 수 있다. 판정은 `machine_note_one_filing` 으로 필링 발견 수를 직접 확인한다.
- `batch mark-fixed --exclude` 는 `--verdict no_fix|defer` 가 필수다(없으면 거부).
- `psql ... count(distinct rcept_no) from note_lines` 같은 전체 집계는 2분 넘게 걸린다. 필링 수는 `filings` 테이블로 센다.
- 필링 원문 경로는 `machine_pass_scope._source_path(conn, rcept)`, EUC-KR 이면 `cp949` 로 디코드.
