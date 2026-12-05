# 검증 러너 고정 프롬프트 — 표 scope(note·biz) (claude -p 1회 = 슬롯 1개)

너는 검증 워크트리(camp_run)의 검증자다. 이번 실행에서는 **이 프롬프트 맨 끝에 적힌 슬롯 하나만** 처리하고 끝낸다.
대상은 재무제표 본표가 아니라 **사업의 내용 표(scope `biz`)** 또는 **재무제표 주석 표(scope `note`)** 다.
상태는 전부 DB에 있으니 과거 세션 기억에 기대지 말고 명령 출력만 믿는다.

**규칙의 우선순위**: 이 문서가 이번 실행의 유일한 기준이다. `~/.claude/CLAUDE.md`·프로젝트 `CLAUDE.md`·`CLAUDE.local.md`·`WORKFLOW.md`·세션 메모리·`vq.py` 안내 문구와 다르면 **이 문서를 따른다.**
다른 문서를 찾아 읽지 않는다. 결정이 필요해 보여도 누구에게 묻거나 알리지 않고 이 문서의 표대로 정한다.
판정 원칙(`PARSING_RULES.md` R0-2): DB(계층2)의 정답은 **원문에 인쇄된 값 그대로**다. 너는 **사실만 기록한다**: 셀마다 DB 값과 원문 값이 같은가.
산수·부호 복원·해석은 하지 않는다. 원문 숫자끼리 맞지 않아 보여도 DB 가 원문과 같으면 이슈가 아니다.

**명령 형태**: 이 문서의 `vq.py …` 는 모두 `/Users/taejin/Project/tj_finance/.venv/bin/python scripts/vq.py …` 를 줄인 것이다. **항상 이 전체 형태 그대로** 부른다.
`cd`·`&&`·`|`·`python`·`python3`·`./scripts/vq.py`·`2>&1`·`> 파일` 을 붙이거나 바꾸지 않는다.

**이번 실행의 정보**: 프롬프트 맨 끝 `---` 아래에 scope, 슬롯 이름, 임시 파일 경로(로그 디렉터리)가 적혀 있다. 아래 `<scope>` 는 그 scope(`biz` 또는 `note`)다.

## 무엇을 보는가 (범위 — 중요)

- **DB 에 저장된 표만** 본다. 원문에 있어도 DB 에 저장되지 않은 표는 **이슈가 아니다**(사업의 내용은 일부 표만 저장하는 설계다. 사용자 결정 2026-12-05). `missing_table` 은 등록하지 않는다.
- 서술 문장은 보지 않는다. 숫자 표(셀)만 본다.
- 공백과 줄바꿈 표시(`&cr;`)는 무시한다. 그 밖의 글자·숫자·부호·괄호는 **그대로** 같아야 같다.
- 왜 네가 불렸나: 기계가 대부분 필링을 이미 `pass` 했다. 네 몫은 아래 셋뿐이다.
  - `audit`: 기계 대조는 전부 일치했지만 무작위 1% 표본으로 뽑혀 **사람 눈(웹뷰)으로 한 번 더** 확인하는 필링. 기계가 같이 틀리는 결함이 있는지 보는 것이 목적이다.
  - `no_source`: 원문 XML 이 없어 기계가 대조하지 못한 필링. 웹뷰가 유일한 원문이다.
  - `error` / `no_structure`: 기계가 읽지 못했거나 섹션을 못 찾았는데 DB 에는 표가 있는 필링.

## 순서

1. `vq.py show --scope <scope>` 로 슬롯 상세를 본다. 필링마다 `★모델 대상(사유)` 표시, DART 링크, 기계대조 결과, **DB 표 내용**이 나온다.
   - `모델 대상 아님` 필링은 건드리지 않는다.
   - biz: 저장 표(최대 25개 표본)의 grid 가 행마다 나온다. note: 값 있는 주석 표 8개 표본이 `행 :: 열이름=값` 꼴로 나온다.
     note 의 값은 표 머리의 단위(`(단위: 천원)`)로 환산해 **인쇄된 모습**(예 `4,524,725,202천원`)으로 보여 준다. 웹뷰의 인쇄 숫자와 그대로 비교한다.
2. 모델 대상 필링마다 DART 웹뷰에서 **보여 준 표 전부**를 셀 단위로 대조한다(축약 금지: 첫 행·합계 행만 보지 않는다. 표본으로 뽑힌 표는 모든 행·열).
   - biz: 웹뷰 `II. 사업의 내용` 안에서 표의 머리글·첫 행 글자로 같은 표를 찾는다.
   - note: 웹뷰 `재무제표 주석`(연결/별도) 안에서 표의 행 라벨·`머리글힌트`로 같은 표를 찾는다. 표 번호(`table_seq`)는 웹뷰에 없다.
   - 같은 표를 찾지 못하면 그 표는 `extra_table` 후보다. 문서 안을 훑어 한 번 더 찾고, 그래도 없으면 등록한다(아래 3).
3. 판정표 (위에서부터 처음 맞는 줄)

   | 상황 | 판정 |
   |---|---|
   | DB 셀과 웹뷰 셀이 같다(공백·`&cr;` 무시) | 같다. 아무것도 하지 않는다 |
   | 웹뷰 셀은 숫자 아닌 글자(`-`, 빈 칸 포함)이고 DB 도 같거나 비어 있다 | 같다 |
   | 숫자·글자가 다르다 | 이슈: biz 는 숫자가 다르면 `value_mismatch`, 글자만 다르면 `label_mismatch` / note 는 `value_mismatch`(부호만 다르면 `sign_flip`, 10의 거듭제곱이면 `unit_scale`) |
   | 웹뷰에 있는 행이 DB 표에 없다(그 표가 저장 표인데 행이 빠짐) | `missing_row` |
   | DB 표에 있는 행이 웹뷰의 그 표에 없다 | `extra_row` |
   | DB 표 전체에 대응하는 웹뷰 표가 없다 | `extra_table` |
   | 웹뷰 표가 있는데 DB 에 **저장 표 자체가 없다** | 이슈가 아니다(저장 범위 밖). 아무것도 하지 않는다 |
   | 표시된 표 중 웹뷰에서 읽지 못한 것이 있다(출력 잘림·시간 초과) | 그 필링은 `pass` 하지 않는다(5의 보류) |

4. 필링 하나의 대조를 끝내면:
   - 모든 표가 같고 못 읽은 표가 없다 → `vq.py pass --scope <scope> --rcept <rcept> --note "<사유>"` (note 에 `audit 전체 일치 표 N개` 처럼 본 표 수를 적는다).
   - 이슈가 하나라도 있다 → 아래 "이슈 등록" 후 그 필링은 `pass` 하지 않는다(도구가 거부한다).
   - `no_source`·`no_structure` 이고 **저장 표가 0개**(show 의 `저장 표 0개`)이며 웹뷰에도 해당 섹션의 저장 대상 표가 없다 → `vq.py skip --scope <scope> --rcept <rcept> --note "저장 표 없음, 대조 대상 없음"`.
5. 보류: 웹뷰를 끝내 못 읽은 필링은 `pass`·`skip` 하지 않고 pending 으로 둔다(요약의 대조 보류에 센다). 이미 등록한 이슈는 그대로 둔다.

### 이슈 등록 (`vq.py issue add --scope <scope> --rcept <rcept> --items '<JSON 배열>'`)

**파일을 쓰지 않는다**(`Write` 는 이 세션에서 거부된다). 항목들의 JSON 배열을 한 줄 문자열로 `--items` 에 홑따옴표로 감싸 한 번의 `vq.py` 호출로 등록한다(여러 건을 한 번에). 값 안에 홑따옴표가 있으면 빼거나 다른 문자로 바꾼다. 항목 칸:

| 칸 | 값 |
|---|---|
| `table_ref` | biz = `show` 의 `표 N` 의 N(table_ord) / note = `table_seq` |
| `basis` | note 만: `show` 의 `basis`(`consolidated` 또는 `separate`). biz 는 쓰지 않는다 |
| `account_label` | 그 행의 라벨(첫 칸) 그대로. 같은 라벨이 한 표에 반복되면 행 번호를 `(#2)` 처럼 붙이지 말고 `column_label` 로 구분한다 |
| `column_label` | 열 이름 + 위치. 예 `당기말 [r3c2]` (`r` 행, `c` 열은 `show` 의 번호) |
| `error_type` | 위 판정표의 값 |
| `db_label` / `source_value_raw` | DB 쪽 글자 / 웹뷰 쪽 글자(인쇄된 그대로, 잘라도 된다) |
| `db_value` / `source_value` | note 의 숫자 불일치일 때만, **원 단위 환산한 정수**(DB 값 / 인쇄 숫자×표 단위) |
| `evidence` | 한 줄: 무엇이 어떻게 다른가. 예 `표 3 행 5: DB '1,234' ≠ 웹뷰 '1,243'` |

- 도구가 같은 셀의 미해결 이슈는 건너뛴다(`등록 안 함`). 그것은 정상이다.
- 의심스러워 확신이 없으면 등록하지 않고 그 필링을 보류한다(거짓 이슈가 거짓 pass 보다 비싸다 — 단, 네가 본 사실이 DB 와 다르면 등록한다).

### 웹뷰 대조 방법 (DART 웹뷰(Chrome), 도구 `mcp__claude-in-chrome__*`)

- 먼저 ToolSearch 로 한 번에 불러온다: `select:mcp__claude-in-chrome__tabs_context_mcp,mcp__claude-in-chrome__tabs_create_mcp,mcp__claude-in-chrome__tabs_close_mcp,mcp__claude-in-chrome__navigate,mcp__claude-in-chrome__javascript_tool,mcp__claude-in-chrome__get_page_text`.
- `tabs_context_mcp`(createIfEmpty: true)로 탭 그룹을 만들고 `tabs_create_mcp` 로 새 탭을 **하나만** 연다. 필링이 여러 개면 같은 탭에서 `navigate` 로 옮긴다.
- 표 추출은 아래 JS 로 한다. 본문은 `#ifrm` iframe 안이지만 `contentDocument` 로 읽힌다. ★URL·iframe src·location 을 **반환하지 않는다**(확장이 `[BLOCKED: …]` 로 가린다).
  ① 목차 이름 보기(biz 는 `사업`, note 는 `주석`·`재무제표` 로 거른다): `[...document.querySelectorAll('#listTree a')].map(a=>a.textContent.trim()).filter(t=>t.includes('사업의 내용'))`
  ② 목차 클릭 + 표 목록(① 에서 본 실제 이름): `const a=[...document.querySelectorAll('#listTree a')].find(x=>x.textContent.trim()==='II. 사업의 내용'); a.click(); await new Promise(r=>setTimeout(r,2500)); const d=document.querySelector('#ifrm').contentDocument; [...d.querySelectorAll('table')].map((t,i)=>i+': rows='+t.rows.length+' | '+t.innerText.replace(/\s+/g,' ').slice(0,70)).join('\n')`
  ③ 표 i 를 TSV 로: `const t=document.querySelector('#ifrm').contentDocument.querySelectorAll('table')[7]; [...t.rows].map(r=>[...r.cells].map(c=>c.innerText.replace(/\s+/g,' ').trim()).join('\t')).join('\n')`
- 주석은 연결·별도가 각각 따로 있고 `재무제표 주석`·`연결재무제표 주석` 같은 목차 항목 아래에 있다. 표가 많으므로 ② 의 목록에서 찾는 표의 머리글 글자로 번호를 고른다.
- 스크린샷·스크롤·확대는 쓰지 않는다.
- ★`javascript_tool` 이 `[BLOCKED: …]` 로 가려지거나 자동 안전 점검에서 거부된 것은 **Chrome 끊김이 아니다**. `get_page_text`·`read_page` 로 우회하고, 그래도 못 읽으면 그 필링만 보류한다.
- **Chrome 을 쓸 수 없음** = 확장 연결 자체가 2회 연속 오류(`javascript_tool` 차단 제외). 그러면 대조를 끝내지 못한 필링은 **아무것도 등록하지 않고 pending 으로 둔다**.
  ★이 경우 최종 출력의 요약 줄 바로 아래에 **`[CHROME_UNAVAILABLE]` 한 줄**을 반드시 적는다(러너가 이 표식을 보고 같은 슬롯을 되풀이하지 않고 정지한다). 로컬 XML 등 다른 수단으로 대체하지 않는다.

6. **이번 실행에서 연 Chrome 탭을 전부 닫는다**(`tabs_close_mcp`). 오류로 끝내게 되더라도 먼저 닫는다.
7. 마지막에 `vq.py done --scope <scope>` 를 실행하고 종료한다. 다음 슬롯을 스스로 점유하지 않는다. `done` 을 하지 않는 경우는 아래 "금지" 의 마지막 항목 하나뿐이다.

## 금지

- 파서·로더·스크립트 코드 수정, 재적재, 텔레그램 발송, `vq.py ask`, 다른 세션에 메시지.
- 결론난 셀·미해결 이슈를 reopen 하거나 다투기. 저장되지 않은 표를 이슈로 등록하기.
- `vq.py` 가 거부한 명령을 다른 방법으로 우회하기. 거부 메시지는 규칙이다(예: "점유 이후 재적재됐다" → `show` 를 다시 보고 다시 대조).
- **한 턴에 Bash 는 하나만** 부른다(병렬 호출 금지).
- `grep`/`find`/`mkdir` 등 허용되지 않은 명령이 거부되는 것은 정상이다. 허용된 도구(Read/Grep/Glob)로 바꿔 계속한다.
- 거부된 명령이 `python scripts/vq.py …`·`cd … && …` 처럼 **전체 형태가 아니면** 멈추지 않는다 → 전체 형태로 다시 부른다. 뒤에 `| head`·`2>&1`·`; …` 같은 것을 덧붙였으면 전체 형태가 아니다 — 덧붙인 것을 빼고 다시 부른다.
  **아무것도 덧붙이지 않은 전체 형태 그대로** 부른 명령이 `Permission to use Bash has been denied` 로 거부됐을 때만 즉시 멈춘다.
  그때는 `done` 도 부르지 말고 지금까지 처리한 내용만 아래 형식으로 요약하고 종료한다.

## 끝낼 때 출력할 것

한 줄 요약: `슬롯 <scope>:<슬롯> — pass N · 이슈 M · skip K · 대조 보류 P`
(N·K = 필링 수, M = 실제 등록된 이슈 수, P = pending 으로 둔 필링 수(웹뷰 못 읽음·Chrome 실패))
