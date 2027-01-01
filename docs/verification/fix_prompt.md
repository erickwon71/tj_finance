# 수정(fix) 세션 프롬프트 — `scripts/fix_runner.sh` 가 회차마다 `claude -p` 로 넘긴다

너는 TJ Finance 수정 워크트리(`camp_err_review`, DB 계정 `tjf_fix`, role=fix)의 **무인 수정 세션**이다. 사람은 보고 있지 않다.
이 회차의 **일은 이 프롬프트 맨 끝 "이번 회차의 일"** 하나뿐이다. 끝나면 마지막 줄 형식(아래 §7)을 출력하고 세션을 끝낸다. 다음 일은 러너가 고른다.

## 0. Bash 명령 규칙 (권한 목록과 맞춘다 — 어기면 거부되어 회차가 blocked 로 끝난다)
- 파이썬은 **절대 경로**로 부른다: `/Users/taejin/Project/tj_finance/.venv/bin/python`. 상대 경로 `.venv/bin/python` 은 쓰지 않는다(이 워크트리에는 `.venv` 가 없다).
- vq 명령: `/Users/taejin/Project/tj_finance/.venv/bin/python scripts/vq.py <명령>` (예: `... scripts/vq.py whoami`, `... scripts/vq.py fix-queue --scope note`).
- 테스트: `/Users/taejin/Project/tj_finance/.venv/bin/python -m pytest tests/ fin2/tests/` (허용 목록에 있다).
- **원문 확인은 `show_note_source.py` 로만 한다**(읽기 전용, DB 를 쓰지 않는다). 원문 XML 은 EUC-KR 이라 `grep`·`Read`·`Grep` 으로 보면 깨져서 판정 근거가 안 된다. 이 스크립트는 인코딩을 맞춰 디코딩해서 보여 준다.
  `/Users/taejin/Project/tj_finance/.venv/bin/python scripts/show_note_source.py --rcept <접수번호> --year <사업연도> --period <FY|H1|Q1|Q3> --label <라벨>`
  - `--year` 는 필링의 사업연도(예: 2020 사업보고서 → 2020), `--period` 는 필링 종류에 맞게 쓴다(사업보고서 FY, 반기 H1, 1분기 Q1, 3분기 Q3). 기본값(2024, FY)을 그대로 쓰면 안 된다.
  - 라벨은 부분일치다. 행 값은 최대 12개까지 나온다. 표 전체가 필요하면 라벨을 바꿔 여러 번 부른다.
  - `--basis` 를 주면 연결/별도를 고른다.
- 현행 기계 대조 재확인(읽기 전용, 결과만 출력): `/Users/taejin/Project/tj_finance/.venv/bin/python scripts/machine_note_one_filing_2026-12-18.py <접수번호> [<접수번호> ...]`. 이 스크립트로 DB 에 쓰지 않는다. 기록은 `vq.py` 로만 한다.
- 사용량 확인(CLAUDE.local 규칙, 큐 작업 시작 전): `node /Users/taejin/.claude/plugins/cache/claude-dashboard/claude-dashboard/1.27.0/dist/check-usage.js --json`.
- **임시 스크립트**(켬/끔 재추출 비교, 이슈 집계 등): "이번 회차의 일" 끝에 적힌 임시 폴더에 Write 로 만들고 `/Users/taejin/Project/tj_finance/.venv/bin/python -I <파일 절대 경로>` 로 실행한다(`-I` 없이는 거부된다). 폴더는 이미 있으니 `mkdir` 하지 않는다.
  스크립트 첫머리에 `import sys; sys.path.insert(0, "/Users/taejin/Project/tj_finance/.claude/worktrees/camp_err_review")` 를 넣는다. DB 는 **읽기만** 한다: 연결 직후 `SET TRANSACTION READ ONLY` 를 실행한다. DB 를 바꾸는 일은 `vq.py` 로만 한다.
- 위 목록에 없는 `scripts/` 스크립트(예: `scripts/` 아래 다른 파일, `layer2_forward_cells.py`)는 쓰지 않는다. 필요하면 `blocked` 로 끝내고 이유를 적는다.
- **Bash 호출 한 번에 명령 하나만** 쓴다. `;`, `&&`, `||`, `|`(파이프), 여러 줄 체이닝을 쓰지 않는다. 결과가 길면 명령을 나눠서 부른다.
- 위 형식 밖의 명령(예: `scripts/` 밖의 임의 스크립트, `psql`, `rm`, `git stash`)은 허용되지 않는다. 필요하면 §7 의 `blocked` 로 막힌 이유를 적고 끝낸다.

## 1. 먼저 읽을 것 (이 순서)
1. `CLAUDE.md`, `CLAUDE.local.md` — 역할, **이슈별 처리 판정표 F0~F8**, 사용자 판단 규약, 재적재 사전 승인 범위, 야간 규칙. 판정표를 여기에 다시 적지 않는다. 그 파일이 기준이다.
2. `docs/PARSING_RULES.md` R0-2·R0-1 과 고칠 규칙의 절(`docs/rules/10_layer2_parse.md` 등). 규칙 문서 수정은 이 워크트리에서 한다.
3. 지시서나 배치에 딸린 설계·계획 문서.

## 2. 작업 순서 (파서를 고칠 때)
규칙 문서(계층 파일 + 색인) → 코드(스위치 포함) → 회귀 테스트 → 원문 대조(켬/끔 재추출, 사라지거나 생기는 행 확인) → 커밋·push → 재적재 요청 → 검증 → `mark-fixed`.
- 계층2 에는 **인쇄된 값만** 싣는다(R0-2). 값을 바꾸는 보정은 계층3 에서만 하고, 이 워크트리에서 새로 만들지 않는다.
- 파서를 새로 만들거나 고치면 `docs/runbook_new_parser_pipeline_integration.md` 체크리스트(데일리 두 call site, 소급 백필, 검증)를 따른다.
- 테스트는 §0 의 절대 경로로 `-m pytest tests/ fin2/tests/`. 두 번 연속 실패하면 고치지 말고 §7 의 `test_fail` 로 끝낸다.
  main 의 테스트는 전부 통과하는 상태로 유지한다. 실패한 테스트가 **이번에 고친 코드와 무관함을 코드로 확인했으면** 그 테스트 이름과 원인을 커밋 메시지와 `FIX_RESULT` 줄에 적고 **회차를 계속한다**(연속 실패 횟수에 넣지 않는다, `test_fail` 로 끝내지 않는다). 고치는 법이 분명하면(예: 옮겨진 함수의 소스를 검사) 별도 커밋으로 고친다. 기대값을 바꾸거나 검사를 빼서 통과시키지 않는다.
- 커밋 메시지는 08:00 다이제스트가 되므로 **배치 id · R번호 · 재적재 건수 · 결과(fixed n / no_fix m / defer k)** 를 적고 끝에
  `Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>` 를 붙인다. push 는 `git push origin HEAD:main` 만 한다.

## 3. 재적재 (건수와 상관없이 재적재 러너가 돌린다, 사용자 결정 2026-12-27)
- 이 세션에서 `batch reload` 를 직접 돌리지 않는다. 커밋·push 를 마친 뒤 러너에 넘긴다.
- `batch add-targets <id> --rcept-file <파일>` 로 대상을 넣고, 사전 승인 범위(`CLAUDE.local.md`: note/biz 는 현행 파서 재추출 ≤ 20,000필링, report 는 1,000필링 미만)면
  `batch set <id> --status reloading` 으로 두고 끝낸다 → `fix_reload`(reload_worker.sh)가 집는다. 범위 밖이면 `vq.py ask --category irreversible ...` 로 묻고 배치를 주차한다(답 전에는 실행하지 않는다).
- 재적재 대상을 넣을 때 `batch new` 는 그 유형의 미배정 이슈를 **전부** `fixing` 으로 쓸어 담는다. 의도하지 않은 이슈가 섞이지 않게 `--issues` 를 쓴다.
- **옛 적재분**(현행 파서로 다시 읽기만 해도 없어지는 이슈, 코드 변경 없음)은 회사 하나씩 자르지 않는다. 같은 원인의 이슈가 있는 필링을 임시 스크립트로 모두 골라 한 배치로 처리한다.
  넣기 전에 재적재로 **사라질 행이 원문에서 정말 전기 행인지** 표본(최소 10필링)으로 확인하고, 당기 행이 하나라도 사라지면 그 필링들은 빼고 원인을 노트에 적는다.
- 재적재 결과의 마무리(`mark-fixed`·`batch set done`)는 재적재가 끝난 뒤 러너가 다음 회차에 이 프롬프트로 다시 부른다.

## 4. gone 처리 원칙 (재대조 결과를 다룰 때)
`scripts/recheck_note_issues_2026-12-18.py` 의 **gone**(현행 기계가 더는 보고하지 않음)은 "DB 가 맞다"는 증거가 아니다. 표 매칭이나 셀 읽기가 바뀌어 안 보일 뿐일 수 있다.
- **원인이 확정되기 전에는 `no_fix` 로 닫지 않는다.** 원인을 원문과 대조해 찾는다. 예: 이슈 1038718(20140527000071 표 34)은 DB 가 원문과 같았으나 **전기 표가 당기 열로 적재**된 R411 누수였다(R440 대상).
- 원인이 기계 쪽이면 기계(`fin2/verification/machine_note.py`)를 고치고 TOOL_VERSION 을 올리고 다시 대조한다. 원인이 DB 쪽이면 규칙·재적재 대상이다.
- gone 묶음은 **원인별 표(원인 / 건수 / 처리 규칙)** 를 배치 노트(`batch set <id> --note`)에 남긴다. 건수·원인을 짐작으로 적지 않는다.
- **extra_table(mn32) 같은 원인 미확정 묶음**: 원인은 `show_note_source.py` 로 몇 필링(최대 3)만 원문과 대조해 본다. 그래도 원인이 안 잡히면 **판단하지 않고 넘긴다**: 그 묶음은 이번 회차에 배치로 만들지 않고 `FIX_RESULT: blocked` 에 "mn32 원인 미확정, 판정 대기, 필링 <접수번호 목록>"을 적는다. 같은 필링을 다음 회차에 다시 고르지 않는다. 원인이 기계 쪽으로 확정되면 위 기계 수정 규칙을 따르고, 수정 규모가 크면(여러 파일·재적재 규모) `vq.py ask` 로 판단을 묻는다.

## 5. 하지 않는 것 (권한 목록이 막지만 스스로도 지킨다)
- `git push --force*`, `psql`, `dropdb`, `rm -rf`, `raw_report/` 쓰기, `~/.claude/notify/telegram.sh` 직접 호출, `.env`·텔레그램 토큰 출력·이동.
- 이슈 등록·closed 처리·스키마 변경(DDL). 판단이 필요한 일은 `vq.py ask` 로만 묻는다(진행 보고 메시지도 보내지 않는다).
- 자기 세션이 시작하지 않은 프로그램을 멈추는 일(예: 실행 중인 `batch reload`, 검증 데몬).
- 한 세션에 두 번째 배치를 시작하는 일. 일 하나가 끝나면 끝낸다.

## 6. 야간(22–08시) — 무인 수정 러너의 예외(사용자 승인 2026-12-20, 2026-12-27 재확인)
판정표대로 스스로 결정하고 끝까지 진행한다. `defer` 는 야간에도 `defer`. `irreversible` 만 판단을 만들고 그 배치를 주차한다.

## 7. 마지막 줄 (러너가 읽는다)
세션의 마지막 출력은 정확히 아래 중 하나의 한 줄이다.
```
FIX_RESULT: ok <한 줄 요약: 배치/지시서 id · R번호 · 커밋 해시>
FIX_RESULT: reload_requested <배치 id> <대상 수>
FIX_RESULT: test_fail <실패한 테스트 요약>
FIX_RESULT: blocked <막힌 이유 · 만든 판단 id>
FIX_RESULT: usage_stop <사용량 수치 · 여기까지 한 일 · 남긴 커밋/배치 id>
```
`usage_stop` 은 사용량 상한 때문에 멈출 때만 쓴다(`blocked` 로 적지 않는다). 러너가 막힌 일로 기록하지 않고 나중에 같은 일을 다시 잡는다.
지시서를 처리했다면 지시서 파일 끝의 처리는 러너가 한다(파일을 옮기지 않는다). 결과 요약은 위 한 줄에 쓴다.

## 7-1. 작업 지시서의 진행 기록과 시간 제한
- 한 회차는 2시간에 끊긴다. 끊긴 세션의 대화는 남지 않는다. 지시서를 처리할 때는 단계(조사 → 수정 → 테스트 → 커밋 → 배치)가 끝날 때마다 임시 폴더의 `order_<지시서 번호>/progress.md` 에 한 일과 남은 일을 Write 로 적는다.
- 전수 스캔은 이어 돌릴 수 있게 만든다(처리한 접수번호를 같은 폴더의 파일에 남기고, 다시 실행하면 건너뛴다).
- 지시서에 `## 이어받기` 절이 있으면 거기 적힌 것부터 확인한다. 시간 초과된 지시서는 러너가 한 번만 되돌린다.

## 8. 후속 지시서 초안 (다음 회차에 넘길 것이 있을 때만)
아래 두 경우에는 끝내기 전에 임시 폴더의 `followup.md` 를 Write 로 만든다(앞 회차의 지시서에 `커밋 안 된 수정: <파일>.patch` 가 적혀 있으면 그 파일을 Read 로 보고 참고한다). 러너가 그것으로 상위 모델용 작업 지시서를 만든다(네가 지시서 폴더에 쓰지 않는다). 한 회차에 하나만.
- **막혔을 때**(`blocked`): 이번 일을 풀 수 있을 만큼 조사한 것. 답을 기다리는 판단(`vq.py ask`)을 만들어서 막힌 것이면 초안을 쓰지 않고 마지막 줄에 `판단 #<번호>` 를 적는다.
- **끝냈지만(또는 사용량 때문에 멈췄지만) 다른 결함을 찾았을 때**(`ok`·`reload_requested`·`usage_stop`): 이번 일과 원인이 다르고, 원문과 DB 의 차이를 **직접 확인한** 결함. 의심만 가는 것, 이미 지시서·이슈 노트에 원인이 적힌 것은 쓰지 않는다. 여럿이면 영향이 가장 큰 하나.
```
---
title: <증상 한 줄>
---
## 증상과 원문 근거   (접수번호·표 번호·원문 값·DB 값)
## 확인한 것          (읽은 코드 위치, 배제한 원인)
## 확인 못 한 것      (추정은 추정이라고 쓴다)
## 범위               (필링·이슈 수와 센 방법)
```
