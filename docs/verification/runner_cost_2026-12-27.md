# 러너 비용 최적화 (지시서 0007, 2026-12-27)

## 상태

**새 배정표는 아직 꺼져 있다.** `scripts/runner_models.json` 의 모든 작업이 `"active": "current"` 이므로 모델과 effort 는 지금까지와 같다.
40건 비교를 통과한 작업만 `candidate` 로 바꾼다. 비교 전에 켜지 않는다.

| 지시서 항목 | 상태 |
|---|---|
| 1. CLI·공식 문서 확인 | **일부**. CLI 2.1.358 파일에서 `--effort` 와 값 `low, medium, high, xhigh, max` 확인. 모델별 지원 여부와 기본값은 **미확인**(무인 세션에서 `claude` 실행·웹 조회가 권한 거부) |
| 2. 기준값·회차 기록 | 완료 |
| 3. 설정 파일 하나 | 완료 (`scripts/runner_models.json`) |
| 4. 상향 1회 제한 | 구현. 배정표의 일부라서 `candidate` 인 작업에만 적용 |
| 5. 새 근거 없는 슬롯 재확인 금지 | 구현, **바로 적용** |
| 6. 발견확인 회사별 묶음 | 구현(지시서 0008), **꺼짐**. `finding` 의 `candidate` 에만 `"group": 4` |
| 7. 40건 비교 | 표본·채점 준비 완료(지시서 0008). **실행은 사람이** 아래 명령으로 한다 |
| 8. 8시 보고 비용 | 구현 |
| 9. 사용량 게이트·자동 opus 하루 한도 | 사용량 게이트는 그대로. 하루 한도는 5건(지시서 0010, 사용자 결정 2026-12-27, 이전 2건) |

## 기준값 (기존 기록, 2026-12-27 집계)

수정 러너(`logs/fix_runner/*/*.json`, 2026-12-23~27). 건수가 적어 참고값이다.

| 작업 | 모델 | 회차 | 합계 $ | 중앙값 $ | 중앙값 초 | 중앙값 출력 토큰 |
|---|---|---|---|---|---|---|
| finish | sonnet 5.6 | 1 | 1.09 | 1.09 | 642 | 27,447 |
| new | sonnet 5.5 | 17 | 4.69 | 0.21 | 40 | 2,906 |
| new | sonnet 5.6 | 2 | 3.40 | 1.70 | 2,178 | 39,829 |
| order | opus 5.6 | 4 | 17.72 | 3.57 | 1,819 | 48,833 |
| order | sonnet 5.6 | 2 | 2.96 | 1.48 | 414 | 38,335 |

검증 러너(`verification.runner_runs`).

| scope | 모델 | 회차 | 합계 $ | 중앙값 $ | 평균 초 | 결론 없음 | 기간 |
|---|---|---|---|---|---|---|---|
| report | haiku | 7,853 | 274.33 | 0.033 | 62 | 56 (0.7%) | 10-10 ~ 12-11 |
| report | sonnet | 5,246 | 3,684.12 | 0.564 | 112 | 472 (9.0%) | 09-24 ~ 12-09 |
| biz | sonnet | 611 | 242.01 | 0.373 | 33 | 45 (7.4%) | 12-05 ~ 12-15 |

"결론 없음" 은 여기서 passed·has_issues 가 아닌 모든 outcome 이다.

## 동작

- 선택·기록: `fin2/verification/model_policy.py`. 회차 기록은 `logs/runner_costs/runs.jsonl`(main 저장소, git 밖).
- 지시서의 `model:` 과 `VQ_*_MODEL` 환경변수는 설정 파일보다 우선한다. haiku 에는 effort 를 주지 않는다(로더가 거부).
- **새 근거 판정(검증)**: 슬롯의 적재 번호·기계 결과·이슈 상태를 묶은 값이 같은데 결론 없는 회차가 2번이면 보류함(그 프로세스에서 다시 잡지 않음). 재적재·이슈 변경이 있으면 값이 달라져 다시 본다.
- **상향(candidate 만)**: 직전의 연속 실패가 `after_failures` 에 닿으면 한 번 상향하고, 상향 회차도 실패하면 보류한다. 수정 러너는 72시간 안의 실패만 센다.
- 8시 보고의 "해결 이슈당 비용" = 24시간 총비용 ÷ 24시간에 fixed 또는 closed 가 된 이슈 수(기계가 닫은 것도 포함).

- **발견확인 묶음(candidate 만)**: 점유한 슬롯과 같은 회사의 발견확인 슬롯을 최대 4개까지 한 세션에 준다(`vq.py runner group`). 같은 근거에서 실패한 적이 있는 슬롯은 혼자 돈다.
  `runner start` 는 슬롯마다, 마무리는 `runner finish-group` 이 슬롯마다 판정·기록한다. 비용·토큰·시간은 슬롯 수로 나눈다. 턴 상한은 60 × 슬롯 수, 시간 상한은 그대로 45분(리스 2시간 안).
  세션이 중간에 끊기면 처음 못 끝낸 슬롯만 실패로 세고, 그 뒤 슬롯은 벌점 없이 돌려놓는다(기록 `not_reached`). 프롬프트는 `verify_prompt.md` + `verify_prompt_group.md` 이고 `verify_prompt.md` 는 바꾸지 않았다.
- 2026-12-27 현재 본문(report) 모델 대기 슬롯은 6개다. 묶음의 절감은 새 연도 검증을 열어 발견확인 슬롯이 다시 많아질 때 생긴다. note·biz 슬롯은 모두 전체대조라 묶지 않는다.

## 40건 비교

### 정답 표본

`scripts/verify_sim/golden_2026-12-27.json` (슬롯·정답·근거). 뽑은 코드는 `golden.py pick`(DB 읽기만).

| 작업 | 정상 | 오류 | 정상의 근거 | 오류 |
|---|---|---|---|---|
| finding | 8 | 8 | 검증자가 발견을 기계오탐으로 판정해 pass, 이슈 이력 없음 | 4개 회사 × (오류 2 + 정상 2): 한 회사가 묶음 하나 |
| full | 8 | 8 | 기계 clean + audit 전체대조 pass, 이슈 이력 없음 | 기계가 놓친 것으로 보여 준다(발견 목록에 없음) |
| recheck | 4 | 4 | 고쳐진 이슈: DB = 원문 → close 가 정답 | 틀린 값이 그대로 남음 → reopen 이 정답 |

- **오류는 심은 것이다.** 지금 본문에는 열린 이슈가 없고, 과거 이슈를 그 셀에 되돌릴 수 있는 슬롯은 18개뿐이었다(회사별 묶음도 못 채운다).
  그래서 기계 clean 필링의 셀 하나에 캠페인에서 나온 유형(숫자 두 자리 바뀜·부호·행 누락·다른 열 값·×1000)의 오류를 넣는다. 스냅샷의 CSV·발견·재확인 줄에만 있고 DB 는 그대로다.
  필링마다 오류가 하나이고 위치를 알므로 "놓쳤다" 를 코드가 판정한다.
- **한계**: 정상 표본의 정답은 과거 판정에 기대므로 참고값이다(판정은 놓친 오류로만 한다). 작업당 오류가 4~8건이라 작은 차이는 잡지 못한다. 심은 오류는 실제 오류보다 단순할 수 있다.

### 실행 (사람이 터미널에서, main 저장소가 이 커밋 이후일 때)

검증 러너가 돌고 있으면 먼저 멈춘다(Chrome 을 함께 쓴다). 아래는 하나씩 차례로 실행한다. 끊기면 같은 명령을 다시 실행하면 이어서 돈다.
기준값(위 표)으로 어림한 비용은 finding 약 $1, full 약 $18, recheck 약 $9 다. recheck 는 따로 잰 값이 없어 sonnet 중앙값으로 계산했다.

```bash
cd /Users/taejin/Project/tj_finance
```

모델별 effort 지원 확인(작은 호출 18번, 결과는 `logs/verify_sim/effort_probe.tsv`):

```bash
bash scripts/verify_sim/effort_probe.sh
```

받아들여졌다고 효과가 있다는 뜻은 아니다. 조용히 무시할 수 있으니 `text` 열의 경고와 출력 토큰을 함께 본다. sonnet 의 `medium` 이 거부되면 full·recheck 비교는 하지 않는다.

스냅샷과 문서 고정:

```bash
.venv/bin/python scripts/verify_sim/golden.py build scripts/verify_sim/golden_2026-12-27.json logs/verify_sim/snap_golden
```

```bash
bash scripts/verify_sim/mkwork.sh g1
```

발견확인(지금: 한 슬롯씩 / 후보: 4개 묶음):

```bash
SNAPDIR=logs/verify_sim/snap_golden TASK=finding bash scripts/verify_sim/run.sh g1 haiku 1
```

```bash
SNAPDIR=logs/verify_sim/snap_golden TASK=finding GROUP=4 bash scripts/verify_sim/run.sh g1 haiku 1
```

```bash
.venv/bin/python scripts/verify_sim/score.py g1 scripts/verify_sim/golden_2026-12-27.json finding haiku_1 haiku-g4_1
```

전체대조(지금: effort 지정 없음 / 후보: medium):

```bash
SNAPDIR=logs/verify_sim/snap_golden TASK=full bash scripts/verify_sim/run.sh g1 sonnet 1
```

```bash
SNAPDIR=logs/verify_sim/snap_golden TASK=full EFFORT=medium bash scripts/verify_sim/run.sh g1 sonnet 1
```

```bash
.venv/bin/python scripts/verify_sim/score.py g1 scripts/verify_sim/golden_2026-12-27.json full sonnet_1 sonnet-medium_1
```

재확인:

```bash
SNAPDIR=logs/verify_sim/snap_golden TASK=recheck bash scripts/verify_sim/run.sh g1 sonnet 1
```

```bash
SNAPDIR=logs/verify_sim/snap_golden TASK=recheck EFFORT=medium bash scripts/verify_sim/run.sh g1 sonnet 1
```

```bash
.venv/bin/python scripts/verify_sim/score.py g1 scripts/verify_sim/golden_2026-12-27.json recheck sonnet_1 sonnet-medium_1
```

`score.py` 가 "바꿔도 된다" 고 한 작업만 `scripts/runner_models.json` 의 `active` 를 `candidate` 로 바꾼다(`tests/test_model_policy.py` 의 현재 동작 테스트도 함께 고친다).
"판정 불가" 면 표시된 폴더를 지우고 다시 돌린다(사용량 한도·Chrome 끊김은 답으로 세지 않는다). 상향 조건은 이 비교로 재지 않는다.

### 비교할 수 없는 작업

수정 작업 4종(`batch_close`·`new_triage`·`rule_design`·`ops_script`)은 **`current` 로 둔다.** verify_sim 은 검증 세션만 흉내 낸다. 수정 세션은 코드·커밋·배치 상태를 바꾸므로 같은 출발점에서 두 번 돌릴 수 없고, 정답이 하나로 정해져 있지도 않다.
비교 방법이 생기기 전에는 `candidate` 로 바꾸지 않는다.

## 주석 전체대조 비교 (지시서 0011, 2026-12-27)

`full` 은 본문(report) 전체대조만 뜻한다. 주석은 `full_note`, 사업의 내용은 `full_biz` 로 따로 켠다(`full_biz` 는 비교가 없어 `current` 뿐이다).
세 작업 모두 지금은 `current` 다. **검증 자동 전환은 이 비교를 기다리지 않는다**: 결정 전이면 현재 설정으로 시작한다.

### 표본

`scripts/verify_sim/golden_note_2026-12-27.json` — 24건(정상 12, 오류 12), 회사당 1건, 2015~2026년. 뽑은 코드는 `golden_note.py pick`(DB 읽기만).

- 정상: `passed` 이고 현행 기계 대조(`mn72`)도 clean 이며 note 이슈 이력이 없는 필링.
- 오류: 전기 행 혼입·행 누락·다른 필링 표 혼입·값 불일치(두 자리 바뀜) 각 3건. **스냅샷에만 심었고 DB 는 그대로다.** 검증자에게 보여 주는 표 8개 안에 있고, 현행 기계 대조가 원문과의 차이로 잡는 것만 골랐다.
- 1~3번은 정상 3건이다(1단계용).

### 한계

- 검증 프롬프트(`verify_prompt_scope.md`)의 "주석 적재 범위" 절(지시서 0012: 당기만 R411 과 그 예외)이 있는 상태로 비교한다. 그 절을 넣은 뒤의 비교 실행은 아직 없다.
- 637슬롯에는 원문 XML 이 없는 필링(`no_source`)이 섞여 있고 표본에는 없다. 예상 절감액은 어림값이다.
- 오류 유형별 3건이라 작은 품질 차이는 잡지 못한다.

### 실행 (사람이 터미널에서, main 저장소가 이 커밋 이후일 때)

검증 러너가 돌고 있으면 먼저 멈춘다(Chrome 을 함께 쓴다). 하나씩 차례로 실행한다.

```bash
cd /Users/taejin/Project/tj_finance
```

main 저장소를 최신으로 맞춘다. `mkwork.sh` 가 그때의 프롬프트를 작업 폴더에 복사해 고정하므로, 먼저 맞추지 않으면 옛 프롬프트로 비교한다.

```bash
git pull --ff-only
```

```bash
grep -c "주석은 당기만 싣는다" docs/verification/verify_prompt_scope.md
```

위 명령이 1 이 아니면 멈춘다.

```bash
.venv/bin/python scripts/verify_sim/golden_note.py build scripts/verify_sim/golden_note_2026-12-27.json logs/verify_sim/snap_note
```

`no longer machine clean` 으로 멈추면 그 필링이 그 뒤에 바뀐 것이다. 표본을 다시 뽑는다.

```bash
bash scripts/verify_sim/mkwork.sh n1
```

1단계 — 정상 3슬롯의 비용과 출력 토큰만 비교한다(품질은 판정하지 않는다).

```bash
SNAPDIR=logs/verify_sim/snap_note TASK=note bash scripts/verify_sim/run.sh n1 sonnet 1 0 3
```

```bash
SNAPDIR=logs/verify_sim/snap_note TASK=note EFFORT=medium bash scripts/verify_sim/run.sh n1 sonnet 1 0 3
```

```bash
.venv/bin/python scripts/verify_sim/score.py n1 scripts/verify_sim/golden_note_2026-12-27.json note sonnet_1 sonnet-medium_1 --stage1
```

"1단계 종료" 면 여기서 끝이고 현재 설정을 유지한다. "1단계 통과" 일 때만 2단계를 돌린다(이미 돌린 3건은 건너뛴다).

```bash
SNAPDIR=logs/verify_sim/snap_note TASK=note bash scripts/verify_sim/run.sh n1 sonnet 1
```

```bash
SNAPDIR=logs/verify_sim/snap_note TASK=note EFFORT=medium bash scripts/verify_sim/run.sh n1 sonnet 1
```

```bash
.venv/bin/python scripts/verify_sim/score.py n1 scripts/verify_sim/golden_note_2026-12-27.json note sonnet_1 sonnet-medium_1
```

채점 결과에 슬롯당 비용, 절감률, 637슬롯 기준 예상 절감액이 나온다. 오류를 하나라도 더 놓치거나 절감률이 10% 미만이면 현재 설정을 유지한다.
"바꿔도 된다" 일 때만 `scripts/runner_models.json` 의 `full_note.active` 를 `candidate` 로 바꾸고 `tests/test_model_policy.py` 의 현재 동작 테스트를 함께 고친다.

## 남은 일

위 명령을 사람이 실행하고, 통과한 작업만 켠다. 모델별 effort 지원과 기본값은 그 실행 전까지 **미확인**이다.
