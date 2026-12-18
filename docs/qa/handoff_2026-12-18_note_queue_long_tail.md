# 인계: note 큐 긴 꼬리 정리 (2026-12-18)

## 이번 세션에서 한 일 (커밋은 모두 main push 완료)
- R428 백필(사용자 결정 #13 A): 15,050필링 재적재 완료(배치 398, 실패 0). 비율 조각 때문에 NULL 이던 쉼표 숫자 셀 282,291 → 49,598(남은 것은 실제 비율 열).
- R429 `5febd89` 모서리 칸이 비고 첫 값 열 머리글이 전기 낱말뿐인 표(공정가치 수준 표, 남성) → 표 전체가 전기. 배치 391.
- R430 + mn54 `6a1d411` `전기 신규계상액`·`당분기 신규계상액` 줄을 기간 안내줄로(메드팩토). 배치 399.
- mn55 + mn56 `8a58478` 기계: `<전기말>` 꺾쇠 마커(크레버스·MSDI), `…보통주식수` 라벨은 주당 행이 아님(컴투스).
- R431 `9f15737` 괄호 설명 붙은 안내줄 `전기말 (감사받지 아니한 재무제표)`(에스디바이오센서). 배치 404.
- 현행 기계가 더 이상 보고하지 않는 이슈 약 1.7만 건을 no_fix 반려(배치 389·392~394·400~403). 재적재로 해소된 건은 fixed(391·395~397·399·404).
- 도구: `scripts/scan_note_fresh_vs_db_2026-12-18.py`(현행 파서 재추출 vs DB 발견 수), `scripts/recheck_note_issues_2026-12-18.py`(현행 기계로 열린 이슈 재대조 → gone/still).

## 남은 note 큐 (`python scripts/vq.py fix-queue --scope note`, ★기본값은 report 범위라 note 가 안 보인다)
- missing_row 1,822 · extra_table 417 · extra_row 409 · value_mismatch 11, 보류(defer) missing_row 약 590.
- 큰 묶음은 소진. 남은 것은 회사별로 원인이 다른 긴 꼬리: 네패스 90·해성옵틱스 80·모헨즈 79·한국비엔씨 64·플레이위드 63·한화엔진 54·프리엠스 52·한샘 46·케이피엠테크 45·리메드 40(missing_row), 한컴위드 90·코메론 54·바이오노트 46(extra_row), 나노신소재 41·유안타증권 38·현대퓨처넷 27(extra_table).
- 미해결로 확인해 둔 모양: 컴투스 20190814002484 표 21 `리스부채 2,839,819` DB 행 자체가 없음 / 이마트·미스토홀딩스·유비벨록스 value_mismatch 39건(배치 391 defer) / 해성옵틱스 `총장부금액` 표 44 / 네패스 `파생상품자산` 표 36 / 모헨즈 `이자부차입금` 표 20.

## 다음 세션 시작 순서
1. `python scripts/vq.py whoami` → `fix-queue --scope note`. 사용량 확인(claude-dashboard check-usage).
2. 새로 쌓인 이슈가 있으면 먼저 `recheck_note_issues` 로 현행 기계 재대조 → gone 은 `batch new --issues` + `batch mark-fixed --exclude <같은 ids> --verdict no_fix` (이미 배치에 든 id 는 빼고).
3. 회사 1곳 필링 1개로 DB 표 vs 원문 표를 직접 비교(원문은 `machine_pass_scope._source_path`, EUC-KR 이면 `decode("euc-kr")`) → 원인이 기계면 `machine_note.py`(TOOL_VERSION 올림), 적재면 `note_scope.py`/`report_lines.py`(규칙 R432~, 스위치+테스트+docs/rules/10_layer2_parse.md+PARSING_RULES 색인).
4. 파서를 고쳤으면 `scan_note_fresh_vs_db` 로 열린 이슈 필링 재스캔 → 나아지는 필링만 배치 재적재 → 재대조 → fixed/defer.

## 함정
- `batch reload` 는 pending/deferred 대상만 다시 한다. 이미 done 인 대상은 같은 배치에서 다시 안 돈다 → 새 배치로 묶는다(옛 배치는 `mark-fixed --release-only` 후 `set --status abandoned`).
- 기계 데몬은 camp_run 워크트리 코드를 쓴다(현재 main 과 같은 커밋). TOOL_VERSION 이 올라가면 새 이슈가 mn 번호 바뀐 채 등록될 수 있다.
- `test_verification_schema.py::test_issue_state_machine_by_role` 은 DB 상태 의존이라 전체 실행 때만 가끔 실패, 단독은 통과.
- 전체 테스트는 `pytest tests/ fin2/tests/` 약 4분.
