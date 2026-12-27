"""verification ops/decisions/runner against a throw-away DB, with real role switching.

Engines are swapped per role by monkeypatching the module-level `engine` the functions use,
so the same code path the CLI takes is exercised as tjf_verify / tjf_fix / admin.
"""
from __future__ import annotations

import json
import shutil
import subprocess
from datetime import datetime, timedelta

import pytest

psycopg2 = pytest.importorskip("psycopg2")
from sqlalchemy import create_engine, event, text  # noqa: E402

from fin2.verification import decisions as dz  # noqa: E402
from fin2.verification import ops, runner  # noqa: E402
from fin2.verification.ops import Slot, VqError  # noqa: E402
from fin2.verification.schema import SCHEMA_SQL  # noqa: E402

TEST_DB = "tjf_vtest_ops"
CORP = "99000002"
R1, R2 = "29990101000011", "29990301000012"
SLOT = Slot(CORP, 2024, "FY")
TABLES = ("corporations", "filings", "report_lines", "stock_prices",
          "report_shares_outstanding", "download_tasks", "layer3_cell_corrections",
          "note_lines", "biz_section_tables")


def _run(*cmd):
    subprocess.run(cmd, check=True, capture_output=True, text=True)


def _engine(user: str | None, actor: str):
    url = f"postgresql://{user + '@' if user else ''}/{TEST_DB}"
    eng = create_engine(url)

    @event.listens_for(eng, "connect")
    def _ident(dbapi_conn, _rec):
        cur = dbapi_conn.cursor()
        cur.execute("SELECT set_config('verification.actor', %s, false)", (actor,))
        cur.execute("SELECT set_config('verification.parser_commit', 'c0ffee', false)")
        dbapi_conn.commit()
        cur.close()
    return eng


@pytest.fixture(scope="module")
def engines():
    if not shutil.which("pg_dump"):
        pytest.skip("postgres client tools not available")
    try:
        psycopg2.connect(dbname="tj_finance").close()
    except psycopg2.OperationalError:
        pytest.skip("local postgres not reachable")
    _run("dropdb", "--if-exists", "--force", TEST_DB)
    _run("createdb", TEST_DB)
    args = ["pg_dump", "--schema-only"]
    for t in TABLES:
        args += ["-t", t]
    dump = subprocess.run(args + ["tj_finance"], check=True, capture_output=True, text=True).stdout
    # The live report_lines carries the verification triggers; they are recreated by
    # schema.sql below, and would fail here because their functions do not exist yet.
    dump = "\n".join(l for l in dump.splitlines() if "verification." not in l)
    subprocess.run(["psql", "-q", "-v", "ON_ERROR_STOP=1", "-d", TEST_DB], input=dump,
                   check=True, capture_output=True, text=True)
    conn = psycopg2.connect(dbname=TEST_DB)
    with conn.cursor() as cur:
        cur.execute(SCHEMA_SQL.read_text(encoding="utf-8"))
        cur.execute("INSERT INTO corporations (corp_code, corp_name, market, stock_code, "
                    "is_active, coverage_class) VALUES (%s, 'TESTCO', 'KOSPI', '123450', true, "
                    "'periodic')", (CORP,))
        for r, amend, day in ((R1, False, "2025-03-01"), (R2, True, "2025-04-01")):
            cur.execute("INSERT INTO filings (rcept_no, corp_code, report_type, fiscal_year, "
                        "fiscal_period, is_amendment, filed_at, report_nm) VALUES "
                        "(%s, %s, 'annual', 2024, 'FY', %s, %s, '사업보고서')",
                        (r, CORP, amend, day))
            for i, (st, b, lab, v) in enumerate((("BS", "consolidated", "자산총계", 100),
                                                  ("IS", "separate", "매출액", 50))):
                cur.execute("INSERT INTO report_lines (corp_code, rcept_no, report_fiscal_year, "
                            "report_fiscal_period, statement, basis, label_raw, value_won, "
                            "row_order, col_index) VALUES (%s,%s,2024,'FY',%s,%s,%s,%s,%s,0)",
                            (CORP, r, st, b, lab, v, i))
    conn.commit()
    conn.close()
    engs = {"admin": _engine(None, "main"), "verify": _engine("tjf_verify", "camp_run"),
            "fix": _engine("tjf_fix", "camp_err_review")}
    yield engs
    for e in engs.values():
        e.dispose()
    _run("dropdb", "--if-exists", "--force", TEST_DB)


@pytest.fixture
def as_role(engines, monkeypatch):
    # The usage probe calls the network; runner bookkeeping must not depend on it in tests.
    monkeypatch.setattr(runner, "usage_snapshot", lambda: (None, None))
    # Never reach the real Telegram from a test (2026-09-24: the usage-limit test did, twice,
    # because only the stop test patched _notify and the stop condition carried over).
    monkeypatch.setattr(runner, "_notify", lambda msg: None)
    monkeypatch.setattr(dz, "tg", lambda method, payload, timeout=20: {"message_id": 0})

    def _use(role: str):
        for mod in (ops, dz, runner):
            monkeypatch.setattr(mod, "engine", engines[role])
    return _use


def _admin_sql(engines, sql, params=None):
    with engines["admin"].begin() as c:
        res = c.execute(text(sql), params or {})
        return res.fetchall() if res.returns_rows else None


def test_init_creates_slot_with_both_filings(engines, as_role):
    as_role("admin")
    res = ops.init_era("2015+")
    assert res["new_filings"] == 2
    assert ops.init_era("2015+")["new_filings"] == 0          # idempotent
    rows = _admin_sql(engines, "SELECT rcept_no, seq_in_slot, is_amendment FROM "
                      "verification.progress_filings WHERE corp_code = :c ORDER BY seq_in_slot",
                      {"c": CORP})
    assert rows == [(R1, 1, False), (R2, 2, True)]


def test_fix_role_cannot_claim(as_role):
    as_role("fix")
    with pytest.raises(VqError):
        ops.claim()


def test_model_ready_slots_counts_what_claim_can_pick(engines, as_role):
    """The runner autostart (scripts/machine_daemon.sh) starts a runner only when this is > 0."""
    as_role("verify")
    with ops.engine.connect() as conn:
        assert ops.model_ready_slots(conn) == 1               # the pending slot
        assert ops.machine_status(conn)["model_ready_slots"] == 1


def test_claim_show_and_pass_gate(engines, as_role):
    as_role("verify")
    assert ops.claim() == SLOT
    with ops.engine.connect() as conn:
        assert ops.model_ready_slots(conn) == 0               # in_progress: nobody else can claim it
    d = ops.slot_detail(SLOT)
    f1 = next(f for f in d["filings"] if f["rcept_no"] == R1)
    assert f1["scope_rows"] == {"sep-is": 1, "con-bs": 1}
    # The amendment is byte-identical to the original in both scopes.
    f2 = next(f for f in d["filings"] if f["rcept_no"] == R2)
    assert f2["identical_to_earlier"] == {R1: ["con-bs", "sep-is"]}

    with pytest.raises(VqError, match="실제 적재 scope"):
        ops.pass_filing(R1, ["con-bs"], "partial")            # sep-is missing
    with pytest.raises(VqError, match="실제 적재 scope"):
        ops.pass_filing(R1, ["con-bs", "sep-is", "con-cf"], "extra")
    ops.pass_filing(R1, ["con-bs", "sep-is"], "full 8-scope comparison")


def test_reload_during_review_rejects_verdict(engines, as_role):
    # admin (daily pipeline) changes R2 while the reviewer holds the lease
    _admin_sql(engines, "UPDATE report_lines SET value_won = 51 WHERE rcept_no = :r "
               "AND statement = 'IS'", {"r": R2})
    as_role("verify")
    with pytest.raises(VqError, match="재적재"):
        ops.pass_filing(R2, ["con-bs", "sep-is"], None)
    d = ops.slot_detail(SLOT)
    f2 = next(f for f in d["filings"] if f["rcept_no"] == R2)
    assert f2["identical_to_earlier"] == {R1: ["con-bs"]}


def test_pass_carries_twin_issues_on_identical_scope(engines, as_role):
    """2026-10-10 run 3705: an amendment byte-identical to a filing with open issues passed
    without comparison. Its identical scope now inherits the twin's unresolved issues."""
    as_role("verify")
    assert ops.claim(SLOT) == SLOT                       # refresh claim_load_seq after the reload
    before = _admin_sql(engines, "SELECT status, verified_load_seq, verified_scopes, "
                        "verified_scope_hashes FROM verification.progress_filings WHERE rcept_no = :r",
                        {"r": R1})[0]
    [src] = ops.add_issues(R1, [{"basis": "consolidated", "statement": "BS",
                                 "account_label": "자산총계", "error_type": "missing_row",
                                 "evidence": "twin test"}])
    res = ops.pass_filing(R2, ["con-bs", "sep-is"], "identical scope skipped")
    assert res["status"] == "has_issues"
    [c] = res["carried_from_twin"]                       # con-bs only — sep-is differs since the reload
    assert c["from_rcept"] == R1 and c["from_issue_id"] == src
    rows = _admin_sql(engines, "SELECT rcept_no, basis, statement, evidence FROM verification.issues "
                      "WHERE issue_id = :i", {"i": c["issue_id"]})
    assert rows[0][:3] == (R2, "consolidated", "BS") and rows[0][3].startswith(f"[쌍둥이 {R1} #{src}]")
    # the carried issue blocks a second pass attempt too, without copying again
    with pytest.raises(VqError, match="미해결"):
        ops.pass_filing(R2, ["con-bs", "sep-is"], None)
    _admin_sql(engines, "DELETE FROM verification.issue_events WHERE issue_id = ANY(:i)",
               {"i": [src, c["issue_id"]]})
    _admin_sql(engines, "DELETE FROM verification.issues WHERE issue_id = ANY(:i)",
               {"i": [src, c["issue_id"]]})
    _admin_sql(engines, "UPDATE verification.progress_filings SET status = :s, verified_load_seq = :l, "
               "verified_scopes = :sc, verified_scope_hashes = CAST(:h AS jsonb) WHERE rcept_no = :r",
               {"s": before[0], "l": before[1], "sc": before[2], "h": json.dumps(before[3]), "r": R1})
    ops.done()


def test_issue_then_done_gives_has_issues(engines, as_role):
    as_role("verify")
    # re-claim own slot refreshes claim_load_seq to the new content
    assert ops.claim(SLOT) == SLOT
    ids = ops.add_issues(R2, [{"basis": "separate", "statement": "IS", "account_label": "매출액",
                               "db_value": 51, "source_value": 50, "source_value_raw": "50",
                               "source_unit": "원", "error_type": "value_mismatch",
                               "evidence": "원문 50, DB 51"}])
    res = ops.done()
    assert res["status"] == "has_issues" and res["outcome"] == "has_issues"
    assert ops.own_slot() is None
    test_issue_then_done_gives_has_issues.issue_id = ids[0]


def test_fix_batch_cycle_and_recheck(engines, as_role, monkeypatch):
    issue_id = test_issue_then_done_gives_has_issues.issue_id
    as_role("fix")
    q = ops.fix_queue()
    assert q["groups"][0]["error_type"] == "value_mismatch"
    b = ops.batch_new("value_mismatch", "test batch", None, "R999")
    assert b["issues"] == 1

    monkeypatch.setattr(ops, "require_clean_pushed_head", lambda: "feedbee")
    # a parked (not fixed) issue is released fixing → open, never marked fixed
    res = ops.batch_mark_fixed(b["batch_id"], exclude=[issue_id], exclude_note="source defect",
                                 verdict="defer")
    assert res["released"] == [issue_id] and res["fixed"] == []
    with ops._Tx(evidence="re-take for test") as c:
        assert c.execute(text("SELECT status FROM verification.issues WHERE issue_id = :i"),
                         {"i": issue_id}).scalar() == "open"
        c.execute(text("UPDATE verification.issues SET status = 'fixing' WHERE issue_id = :i"),
                  {"i": issue_id})
    res = ops.batch_mark_fixed(b["batch_id"])
    assert res["fixed"] == [] and res["not_fixed"]           # no reload yet → refused
    with engines["fix"].begin() as c:                          # the "reload" of the fix
        c.execute(text("UPDATE report_lines SET value_won = 50 WHERE rcept_no = :r "
                       "AND statement = 'IS'"), {"r": R2})
    res = ops.batch_mark_fixed(b["batch_id"])
    assert res["fixed"] == [issue_id]

    as_role("verify")
    rows = ops.recheck_list(SLOT)
    assert rows[0]["db_value_now"] == [50]
    # claim prefers the slot with a fixed issue waiting
    assert ops.claim() == SLOT
    with pytest.raises(Exception):
        ops.transition(issue_id, "reopened", None)             # evidence required
    ops.transition(issue_id, "closed", "원문 50 = DB 50 재확인")
    d = ops.slot_detail(SLOT)
    f2 = next(f for f in d["filings"] if f["rcept_no"] == R2)
    assert f2["status"] == "pending"
    ops.pass_filing(R2, ["con-bs", "sep-is"], "재대조 완료")
    assert ops.done()["status"] == "passed"


def test_passed_slot_demoted_by_fix_reload_with_changed_scope(engines, as_role):
    as_role("fix")
    with engines["fix"].begin() as c:
        c.execute(text("UPDATE report_lines SET value_won = 101 WHERE rcept_no = :r "
                       "AND statement = 'BS'"), {"r": R1})
    as_role("verify")
    d = ops.slot_detail(SLOT)
    assert d["slot"]["status"] == "pending"
    f1 = next(f for f in d["filings"] if f["rcept_no"] == R1)
    assert f1["status"] == "pending" and f1["changed_since_verified"] == ["con-bs"]


# ─────────────────────────────── decisions ───────────────────────────────
OPTS = [{"key": "A", "label": "지금 실행", "consequence": "2시간 재적재"},
        {"key": "B", "label": "보류", "consequence": "배치 주차"}]
DAY = datetime(2026, 9, 24, 14, 0)
NIGHT = datetime(2026, 9, 24, 23, 30)


def test_decision_gate(as_role):
    as_role("fix")
    with pytest.raises(VqError, match="스스로 결정"):
        dz.ask(category="progress", question="q", options=OPTS, recommended="A",
               dedupe_key="k0", now=DAY, send=False)
    with pytest.raises(VqError, match="2~4"):
        dz.ask(category="policy", question="q", options=OPTS[:1], recommended="A",
               dedupe_key="k0", now=DAY, send=False)
    with pytest.raises(VqError, match="권장안"):
        dz.ask(category="policy", question="q", options=OPTS, recommended="Z",
               dedupe_key="k0", now=DAY, send=False)
    with pytest.raises(VqError, match="consequence"):
        dz.ask(category="policy", question="q",
               options=[{"key": "A", "label": "x", "consequence": ""}, OPTS[1]],
               recommended="A", dedupe_key="k0", now=DAY, send=False)
    with pytest.raises(VqError, match="야간"):
        dz.ask(category="policy", question="q", options=OPTS, recommended="A",
               dedupe_key="k0", now=NIGHT, send=False)
    as_role("verify")
    with pytest.raises(VqError):
        dz.ask(category="policy", question="q", options=OPTS, recommended="A",
               dedupe_key="k0", now=DAY, send=False)


def test_decision_dedupe_cap_answer_and_expiry(engines, as_role):
    as_role("fix")
    a = dz.ask(category="irreversible", question="R999 백필?", options=OPTS, recommended="A",
               dedupe_key="k1", now=NIGHT, send=False)
    assert a["reason"].startswith("야간")                     # created, held for the digest
    assert dz.ask(category="irreversible", question="R999 백필?", options=OPTS,
                  recommended="A", dedupe_key="k1", now=NIGHT, send=False)["decision_id"] == a["decision_id"]
    b = dz.ask(category="policy", question="정책?", options=OPTS, recommended="B",
               dedupe_key="k2", now=DAY, send=False)
    dz.ask(category="scope", question="범위?", options=OPTS, recommended="A",
           dedupe_key="k3", now=DAY, send=False)
    with pytest.raises(VqError, match="3건"):
        dz.ask(category="scope", question="넷째", options=OPTS, recommended="A",
               dedupe_key="k4", now=DAY, send=False)

    with engines["fix"].connect() as c:
        nonce = c.execute(text("SELECT nonce FROM verification.decisions WHERE decision_id=:i"),
                          {"i": b["decision_id"]}).scalar()
    assert dz.record_answer(b["decision_id"], key="A", via="telegram", nonce="bad")[0] is False
    assert dz.record_answer(b["decision_id"], key="A", via="telegram", nonce=nonce)[0] is True
    assert dz.record_answer(b["decision_id"], key="B", via="telegram", nonce=nonce)[0] is False

    # Force both remaining pending ones past expiry.
    _admin_sql(engines, "UPDATE verification.decisions SET expires_at = now() - interval '1 min' "
               "WHERE status = 'pending'")
    expired = dz.expire_due()
    with engines["fix"].connect() as c:
        rows = dict(c.execute(text("SELECT category, status FROM verification.decisions "
                                   "WHERE dedupe_key IN ('k1', 'k3')")).fetchall())
    assert rows == {"irreversible": "pending", "scope": "expired"}   # irreversible never auto
    assert len(expired) == 1


def test_bot_ignores_foreign_chat_and_records_tap(engines, as_role, monkeypatch):
    as_role("admin")
    sent = []
    monkeypatch.setattr(dz, "tg", lambda method, payload, timeout=20: sent.append(method) or {})
    with engines["admin"].connect() as c:
        d = c.execute(text("SELECT decision_id, nonce FROM verification.decisions "
                           "WHERE status = 'pending' AND category = 'irreversible'")).fetchone()
    upd = {"update_id": 1, "callback_query": {
        "id": "x", "from": {"id": 666}, "message": {"chat": {"id": 666}},
        "data": f"d:{d[0]}:A:{d[1]}"}}
    assert dz.handle_update(upd, "111").startswith("ignored")
    upd["callback_query"]["from"]["id"] = 111
    upd["callback_query"]["message"]["chat"]["id"] = 111
    line = dz.handle_update(upd, "111")
    assert "A 지금 실행" in line
    with engines["admin"].connect() as c:
        assert c.execute(text("SELECT status, answer_key, answered_via FROM verification.decisions "
                              "WHERE decision_id = :i"), {"i": d[0]}).fetchone() == (
            "answered", "A", "telegram")


# ─────────────────────────────── runner ───────────────────────────────
def _fake_log(tmp_path, name, payload):
    p = tmp_path / name
    p.write_text(json.dumps(payload), encoding="utf-8")
    return p


def test_runner_deferred_slot_is_not_a_failure(engines, as_role, tmp_path, monkeypatch):
    """A session that handed the slot back pending (waiting for a fresh machine comparison)
    is not a failure: no retry penalty and it never trips the consecutive-failure stop."""
    monkeypatch.setattr(runner, "_notify", lambda msg: None)
    as_role("verify")
    for i in range(4):
        slot = ops.claim(SLOT)
        run_id = runner.start(slot, "sonnet")
        ops.release(slot, failed=False, note="deferred test")
        log = _fake_log(tmp_path, f"d{i}.json", {"type": "result", "is_error": False,
                                                 "num_turns": 5, "result": "deferred",
                                                 "usage": {"input_tokens": 10,
                                                           "output_tokens": 3}})
        res = runner.finish(run_id, log, 0)
        assert res["outcome"] == "deferred"
        assert res["stop"] is False
    assert ops.slot_status(SLOT) == "pending"


def test_runner_classifies_incomplete_and_stops_after_three(engines, as_role, tmp_path,
                                                             monkeypatch):
    monkeypatch.setattr(runner, "_notify", lambda msg: None)
    as_role("verify")
    outcomes = []
    for i in range(3):
        slot = ops.claim(SLOT) if ops.own_slot() is None else ops.own_slot()
        run_id = runner.start(slot, "sonnet")
        log = _fake_log(tmp_path, f"r{i}.json", {"type": "result", "is_error": False,
                                                 "num_turns": 5, "result": "stopped early",
                                                 "usage": {"input_tokens": 10,
                                                           "output_tokens": 3}})
        res = runner.finish(run_id, log, 0)
        outcomes.append(res["outcome"])
        if res["outcome"] == "blocked":
            break
    assert outcomes[0] == "incomplete"
    assert res["stop"] is True
    assert ops.slot_status(SLOT) == "blocked"


def test_runner_usage_limit_has_no_retry_penalty(engines, as_role, tmp_path):
    _admin_sql(engines, "UPDATE verification.progress SET status='pending', retry_count=0 "
               "WHERE corp_code=:c", {"c": CORP})
    as_role("verify")
    slot = ops.claim(SLOT)
    run_id = runner.start(slot, "sonnet")
    log = _fake_log(tmp_path, "lim.json", {"type": "result", "is_error": True,
                                           "result": "Claude AI usage limit reached|4102444800"})
    res = runner.finish(run_id, log, 1)
    assert res["outcome"] == "usage_limit" and res["sleep_until"].startswith("2100-01-01")
    with engines["admin"].connect() as c:
        assert c.execute(text("SELECT status, retry_count FROM verification.progress "
                              "WHERE corp_code=:c"), {"c": CORP}).fetchone() == ("pending", 0)
    assert runner.budget_state()["wait_seconds"] > 0


def test_runner_tool_denied_has_no_retry_penalty(engines, as_role, tmp_path):
    # handoff §2: ~14 parallel Bash calls tripped dontAsk into denying every further Bash
    # call, including the final `done` — the model's only recourse was a text summary.
    _admin_sql(engines, "UPDATE verification.progress SET status='pending', retry_count=0 "
               "WHERE corp_code=:c", {"c": CORP})
    as_role("verify")
    slot = ops.claim(SLOT)
    run_id = runner.start(slot, "sonnet")
    log = _fake_log(tmp_path, "denied.json", {
        "type": "result", "is_error": False, "num_turns": 52,
        "result": "I hit a hard blocker: Bash access was completely revoked mid-session "
                  "(every `vq.py` call, including read-only `show`, now returns \"Permission "
                  "to use Bash has been denied because Claude Code is running in don't ask "
                  "mode\"). I cannot execute any more `vq.py` commands, including the final "
                  "`done`."})
    res = runner.finish(run_id, log, 0)
    assert res["outcome"] == "tool_denied"
    with engines["admin"].connect() as c:
        assert c.execute(text("SELECT status, retry_count FROM verification.progress "
                              "WHERE corp_code=:c"), {"c": CORP}).fetchone() == ("pending", 0)


def test_runner_tool_denied_paraphrased_still_detected(engines, as_role, tmp_path):
    # 2026-09-26 14:3x (runs 393/394, same day as the fix above): the model paraphrased the
    # denial instead of quoting the tool error verbatim, so the literal-string match missed it
    # and the runner stopped itself again 3 slots later. Only "don't ask mode" survived intact.
    _admin_sql(engines, "UPDATE verification.progress SET status='pending', retry_count=0 "
               "WHERE corp_code=:c", {"c": CORP})
    as_role("verify")
    slot = ops.claim(SLOT)
    run_id = runner.start(slot, "sonnet")
    log = _fake_log(tmp_path, "denied_paraphrase.json", {
        "type": "result", "is_error": False, "num_turns": 10,
        "result": "Bash access was denied (\"don't ask mode\" permission denial) on my very "
                  "first attempted write action. Per the runner's explicit rule, I must not "
                  "retry and must stop immediately."})
    res = runner.finish(run_id, log, 0)
    assert res["outcome"] == "tool_denied"
    with engines["admin"].connect() as c:
        assert c.execute(text("SELECT status, retry_count FROM verification.progress "
                              "WHERE corp_code=:c"), {"c": CORP}).fetchone() == ("pending", 0)


def test_runner_tool_denied_detected_via_permission_denials_field(engines, as_role, tmp_path):
    # 2026-09-26 16:0x-16:3x (runs 407/408/409): the paraphrase kept drifting with no fixed
    # phrase at all ("Bash 권한이 거부되었습니다", "triggered by a routine `grep` call") - a text
    # regex can never keep up. Claude Code attaches a structured `permission_denials` array to
    # the result JSON regardless of wording; that field is now the primary signal.
    _admin_sql(engines, "UPDATE verification.progress SET status='pending', retry_count=0 "
               "WHERE corp_code=:c", {"c": CORP})
    as_role("verify")
    slot = ops.claim(SLOT)
    run_id = runner.start(slot, "sonnet")
    log = _fake_log(tmp_path, "denied_structured.json", {
        "type": "result", "is_error": False, "num_turns": 49,
        "permission_denials": [{"tool_name": "Bash", "tool_use_id": "toolu_x",
                                "tool_input": {"command": "grep -n foo bar.md"}}],
        "result": "Bash 권한이 거부되었습니다. 지침에 따라 재시도하지 않고 즉시 멈춥니다."})
    res = runner.finish(run_id, log, 0)
    assert res["outcome"] == "tool_denied"
    with engines["admin"].connect() as c:
        assert c.execute(text("SELECT status, retry_count FROM verification.progress "
                              "WHERE corp_code=:c"), {"c": CORP}).fetchone() == ("pending", 0)


def test_chrome_unavailable_detection():
    assert runner.chrome_unavailable("요약\n[CHROME_UNAVAILABLE]\n연결을 복구하면 다시 돌려야 한다")
    assert runner.chrome_unavailable("Chrome 확장이 연결되지 않아 `tabs_context_mcp` 가 2회 연속 오류였다")
    assert not runner.chrome_unavailable("슬롯 A — pass 2 · 이슈 0 · skip 0 · 대조 보류 0")
    assert not runner.chrome_unavailable("")


def test_runner_chrome_unavailable_stops_without_retry_penalty(engines, as_role, tmp_path):
    """2026-10-26: Chrome disconnected -> the session handed the slot back pending, finish()
    called it `deferred` and the loop re-claimed the same slot 21 times (~$9.5)."""
    _admin_sql(engines, "UPDATE verification.progress SET status='pending', retry_count=0 "
               "WHERE corp_code=:c", {"c": CORP})
    as_role("verify")
    # (a) the session released the slot itself (pending) and reported the marker
    slot = ops.claim(SLOT)
    run_id = runner.start(slot, "sonnet")
    ops.release(slot, failed=False, note="chrome test")
    log = _fake_log(tmp_path, "chrome_a.json", {
        "type": "result", "is_error": False, "num_turns": 6,
        "result": "슬롯 x — pass 0 · 이슈 0 · 대조 보류 1\n[CHROME_UNAVAILABLE]\n연결 복구 필요"})
    res = runner.finish(run_id, log, 0)
    # 2026-11-24: the first two chrome_down runs relaunch Chrome and keep going
    assert res["outcome"] == "chrome_down" and res["stop"] is False
    # (b) the session ended while still holding the slot: released without a retry penalty
    slot = ops.claim(SLOT)
    run_id = runner.start(slot, "sonnet")
    log = _fake_log(tmp_path, "chrome_b.json", {
        "type": "result", "is_error": False, "num_turns": 6,
        "result": "Chrome 확장이 연결되지 않아 대조를 하지 못했다"})
    res = runner.finish(run_id, log, 0)
    assert res["outcome"] == "chrome_down" and res["stop"] is False
    # (c) the third in a row stops the runner (Chrome could not be brought back)
    slot = ops.claim(SLOT)
    run_id = runner.start(slot, "sonnet")
    res = runner.finish(run_id, log, 0)
    assert res["outcome"] == "chrome_down" and res["stop"] is True
    with engines["admin"].connect() as c:
        assert c.execute(text("SELECT status, retry_count FROM verification.progress "
                              "WHERE corp_code=:c"), {"c": CORP}).fetchone() == ("pending", 0)
        assert c.execute(text("SELECT outcome FROM verification.runner_runs "
                              "WHERE run_id=:r"), {"r": run_id}).scalar() == "chrome_down"


def test_chrome_marker_mentioned_in_prose_is_not_chrome_down():
    """A summary that only mentions the marker must not stop the runner."""
    assert runner.chrome_unavailable("요약\n[CHROME_UNAVAILABLE]\n복구 필요")
    assert runner.chrome_unavailable("요약\n  [CHROME_UNAVAILABLE]  ")
    assert not runner.chrome_unavailable(
        "Chrome 연결 자체는 살아 있었으므로 `[CHROME_UNAVAILABLE]` 표식은 붙이지 않았습니다.")


def test_blocked_slot_is_unblocked_only_by_a_content_changing_reload(engines, as_role):
    """2026-10-26: six blocked slots kept their old machine verdict after their filings were
    reloaded from the web-view print and could never be re-verified."""
    _admin_sql(engines, "UPDATE verification.progress SET status='blocked', retry_count=3 "
               "WHERE corp_code=:c", {"c": CORP})
    as_role("fix")
    with engines["fix"].begin() as c:       # same content -> not a new load
        c.execute(text("UPDATE report_lines SET value_won = value_won WHERE rcept_no = :r"),
                  {"r": R1})
    as_role("verify")
    assert ops.slot_status(SLOT) == "blocked"
    as_role("fix")
    with engines["fix"].begin() as c:       # changed content -> clean start
        c.execute(text("UPDATE report_lines SET value_won = 102 WHERE rcept_no = :r "
                       "AND statement = 'BS'"), {"r": R1})
    with engines["admin"].connect() as c:
        assert c.execute(text("SELECT status, retry_count FROM verification.progress "
                              "WHERE corp_code=:c"), {"c": CORP}).fetchone() == ("pending", 0)
        assert c.execute(text("SELECT count(*) FROM verification.progress_events "
                              "WHERE corp_code=:c AND action='unblocked_by_reload'"),
                         {"c": CORP}).scalar() == 1


def test_reopen_after_batch_done_clears_stale_fix_batch_id(engines, as_role):
    # handoff docs/qa/handoff_2026-09-26_full_automation.md §5: reopening an issue whose
    # fix_batch_id points at an already-finished batch used to leave it invisible to both the
    # "unassigned" (fix_batch_id IS NULL) and "active batch" fix-queue views.
    issue_id = _admin_sql(engines, """
        INSERT INTO verification.issues
            (corp_code, fiscal_year, fiscal_period, rcept_no, basis, statement, account_label,
             error_type)
        VALUES (:c, 2024, 'FY', :r, 'consolidated', 'BS', '자산총계', 'value_mismatch')
        RETURNING issue_id""", {"c": CORP, "r": R1})[0][0]

    as_role("fix")
    b = ops.batch_new("value_mismatch", "test stale-batch cleanup", [issue_id], "R_STALE")
    assert b["issues"] == 1

    _admin_sql(engines, "UPDATE verification.issues SET status='fixed', "
               "fixed_parser_commit='deadbeef' WHERE issue_id=:i", {"i": issue_id})

    as_role("admin")
    ops.batch_set(b["batch_id"], status="done")

    as_role("verify")
    ops.transition(issue_id, "closed", "임시 종료")
    row = _admin_sql(engines, "SELECT fix_batch_id, status FROM verification.issues "
                      "WHERE issue_id=:i", {"i": issue_id})[0]
    assert row == (b["batch_id"], "closed")           # closed keeps the batch link (audit trail)

    ops.transition(issue_id, "reopened", "재검토 필요")
    row = _admin_sql(engines, "SELECT fix_batch_id, status FROM verification.issues "
                      "WHERE issue_id=:i", {"i": issue_id})[0]
    assert row == (None, "reopened")                  # reopened into a done batch → auto-cleared

    as_role("fix")
    assert issue_id in [i["issue_id"] for i in ops.issues_of_type("value_mismatch")]


def test_batch_set_done_refuses_when_issues_still_fixing(engines, as_role, monkeypatch):
    # 2026-09-30 (user report): batch #22 ("source_defect 180건 전수조사 — 원문결함 확인,
    # 코드수정 불필요") was closed `done` with 183 issues still `fixing` — the trigger had
    # refused `fixed` (no data actually changed, so it's a false positive) and nobody ran
    # `--exclude` to release them `fixing -> open` first. Those issues became permanent
    # orphans: fix_batch_id still points at a `done` batch (invisible to fix_queue's
    # unassigned view), not `fixed`, not `open` — nobody works them ever again.
    issue_id = _admin_sql(engines, """
        INSERT INTO verification.issues
            (corp_code, fiscal_year, fiscal_period, rcept_no, basis, statement, account_label,
             error_type)
        VALUES (:c, 2024, 'FY', :r, 'separate', 'BS', '자본총계', 'source_defect')
        RETURNING issue_id""", {"c": CORP, "r": R1})[0][0]

    as_role("fix")
    b = ops.batch_new("source_defect", "test orphan-fixing guard", [issue_id], "R_ORPHAN")

    with pytest.raises(VqError, match="fixing"):
        ops.batch_set(b["batch_id"], status="done")

    # the documented way out: release it fixing -> open with a note, *then* close the batch.
    monkeypatch.setattr(ops, "require_clean_pushed_head", lambda: "feedbee")
    res = ops.batch_mark_fixed(b["batch_id"], exclude=[issue_id], exclude_note="원문결함, 코드수정 불필요",
                                 verdict="defer")
    assert res["released"] == [issue_id]
    ops.batch_set(b["batch_id"], status="done")  # no longer raises

    row = _admin_sql(engines, "SELECT status, fix_batch_id FROM verification.issues "
                      "WHERE issue_id=:i", {"i": issue_id})[0]
    assert row == ("open", None)                 # auto-cleared: the batch is now done

    # 2026-09-30 (user report): batch #59 released 225 issues this exact way and they came
    # straight back into fix_queue looking like brand-new defects — issues_of_type() must
    # surface that this one was already investigated and released as a false positive.
    # 2026-10-09: a defer release is held back from the queue groups and from `batch new`'s
    # default pick (it used to be swept up by every new batch), but stays listable.
    as_role("fix")
    q = ops.fix_queue()
    assert not any(x["error_type"] == "source_defect" for x in q["groups"])
    assert {"error_type": "source_defect", "n": 1} in q["held"]
    assert not any(x["issue_id"] == issue_id for x in ops.issues_of_type("source_defect"))
    r = next(x for x in ops.issues_of_type("source_defect", held=True) if x["issue_id"] == issue_id)
    assert r["released_batch_id"] == str(b["batch_id"])
    assert "원문결함, 코드수정 불필요" in r["released_note"]
    nb = ops.batch_new("source_defect", "default pick skips held issues", None)
    assert nb["issues"] == 0


def test_pace_wait_rules():
    from datetime import datetime, timezone
    now = datetime(2026, 9, 24, 4, 0, tzinfo=timezone.utc)
    week_end = "2026-09-29T04:00:00Z"          # 5 of 7 days left -> ceiling 100-40*5/7-5 = 66.4
    kw = dict(max_5h=70, reserve_7d=40, safety_7d=5, now=now)
    base = {"fiveHourPercent": 10, "fiveHourReset": "2026-09-24T05:00:00Z",
            "sevenDayReset": week_end}
    assert runner.pace_wait({**base, "sevenDayPercent": 58}, **kw) == (0, None)
    w, why = runner.pace_wait({**base, "sevenDayPercent": 67}, **kw)
    assert w == 1800 and "ceiling 66.4" in why
    # near the reset the ceiling rises: 1 hour left -> ~94.8
    late = datetime(2026, 9, 29, 3, 0, tzinfo=timezone.utc)
    assert runner.pace_wait({**base, "sevenDayPercent": 90}, **{**kw, "now": late}) == (0, None)
    # weekly relaxation: 24 h left -> 95%, no further step (user decision 2026-12-27)
    kw0 = dict(max_5h=93, reserve_7d=0, safety_7d=10)
    def week(pct, hours_left):
        n = datetime(2026, 9, 24, 4, 0, tzinfo=timezone.utc)
        reset = n.replace(hour=4) + __import__("datetime").timedelta(hours=hours_left)
        return runner.pace_wait({"sevenDayPercent": pct, "sevenDayReset": reset.isoformat()}, now=n, **kw0)
    assert week(89.9, 48)[0] == 0 and week(90, 48)[0] == 1800        # far from reset: 90
    assert week(94.9, 24)[0] == 0 and week(95, 24)[0] == 1800         # 24 h left: 95
    assert week(95, 25)[0] == 1800                                    # just outside
    assert week(94.9, 6)[0] == 0 and week(95, 6)[0] == 1800           # 6 h left: still 95
    # 5h window hot -> wait until its reset (1 hour)
    w, why = runner.pace_wait({**base, "fiveHourPercent": 75, "sevenDayPercent": 30}, **kw)
    assert w == 3600 and "5h" in why
    # no data never blocks
    assert runner.pace_wait({}, **kw) == (0, None)


def test_hours_wait_window():
    """kv runner.full_model_hours (Pro plan, 2026-11-17): full-model slots run only inside it."""
    from datetime import datetime
    at = lambda h, m=0: datetime(2026, 11, 18, h, m)
    # wrapping window 22-8: 22:00-07:59 inside
    for h in (22, 23, 0, 3, 7):
        assert runner.hours_wait("22-8", at(h, 30)) == 0
    assert runner.hours_wait("22-8", at(8)) == 14 * 3600
    assert runner.hours_wait("22-8", at(21, 30)) == 30 * 60
    # plain window 9-18
    assert runner.hours_wait("9-18", at(12)) == 0
    assert runner.hours_wait("9-18", at(18)) == 15 * 3600       # next day 09:00
    assert runner.hours_wait("9-18", at(8, 59, )) == 60
    # empty / malformed never blocks
    for spec in ("", None, "x", "5-5", "25-3"):
        assert runner.hours_wait(spec, at(12)) == 0


def test_claim_exclude_skips_named_slots(engines, as_role):
    """The runner hands back a full-model slot outside its hours and claims past it."""
    as_role("verify")
    _admin_sql(engines, "UPDATE verification.progress SET status = 'pending', claimed_by = NULL, "
                        "lease_until = NULL WHERE corp_code = :c", {"c": CORP})
    pending = _admin_sql(engines, "SELECT count(*) FROM verification.progress WHERE corp_code = :c "
                                  "AND status = 'pending'", {"c": CORP})[0][0]
    assert pending == 1
    assert ops.claim(exclude=[SLOT]) is None
    got = ops.claim(exclude=[Slot(CORP, 2023, "FY")])
    assert got == SLOT
    assert ops.release(SLOT, failed=False)["status"] == "pending"
    row = _admin_sql(engines, "SELECT retry_count FROM verification.progress WHERE corp_code = :c "
                              "AND fiscal_year = 2024 AND fiscal_period = 'FY'", {"c": CORP})[0]
    assert row[0] == 0


def test_strip_label_disambiguator():
    # camp_run appends "[period]" (or similar) to disambiguate a label that repeats across SCE
    # year blocks, to satisfy ux_vissues_active_cell — report_lines.label_raw never carries it.
    assert ops._strip_label_disambiguator("당기순이익(손실) [2022.01.01~2022.12.31]") \
        == "당기순이익(손실)"
    assert ops._strip_label_disambiguator("당기순이익(손실)[제20기(2017)1분기 비교]") \
        == "당기순이익(손실)"
    assert ops._strip_label_disambiguator("자기주식 소각 (단위: 주) [2017블록]") \
        == "자기주식 소각 (단위: 주)"
    # an ordinary label, or one whose own text just happens to end in "]", is left alone
    assert ops._strip_label_disambiguator("매출액") is None
    assert ops._strip_label_disambiguator("[camp_run#1] 결측") is None

    # column_label's "열=" prefix hits the exact same failure mode (카카오 13건, 2026-09-26):
    # report_lines.col_label never carries it, so it must be stripped before matching.
    assert ops._strip_column_label_prefix("열=자본>자본 합계") == "자본>자본 합계"
    assert ops._strip_column_label_prefix("자본>자본 합계") == "자본>자본 합계"
    assert ops._strip_column_label_prefix(None) is None


def test_duplicate_sce_label_recheck_and_add_issues_backfill_db_label(engines, as_role):
    # 2026-09-26: 알테오젠 8건 + 카카오 13건이 이 정확한 패턴으로 거짓 reopen 됐다 — 같은 SCE 표에
    # 라벨이 두 연도 블록에 반복되고, account_label 에 "[기간]" 을 덧붙여 등록했는데 db_label 을
    # 채우지 않아 recheck 조회가 report_lines.label_raw 와 영원히 불일치했다.
    dup_label = "당기순이익(손실)"
    for v, ro, cl in ((-100, 90, "2022년 구간"), (-200, 92, "2023년 구간")):
        _admin_sql(engines, "INSERT INTO report_lines (corp_code, rcept_no, report_fiscal_year, "
                   "report_fiscal_period, statement, basis, label_raw, col_label, value_won, "
                   "row_order, col_index) VALUES (:c, :r, 2024, 'FY', 'SCE', 'consolidated', "
                   ":l, :cl, :v, :ro, 0)",
                   {"c": CORP, "r": R1, "l": dup_label, "cl": cl, "v": v, "ro": ro})

    as_role("verify")
    assert ops.claim(SLOT) == SLOT
    ids = ops.add_issues(R1, [{"basis": "consolidated", "statement": "SCE",
                               "account_label": f"{dup_label} [2023.01.01~2023.12.31]",
                               "column_label": "2023년 구간",
                               "source_value": 200, "source_value_raw": "(200)",
                               "source_unit": "원", "error_type": "missing_row",
                               "evidence": "원문 2023년 구간 값이 DB에 없음"}])
    ops.done()

    row = _admin_sql(engines, "SELECT db_label FROM verification.issues WHERE issue_id = :i",
                      {"i": ids[0]})[0]
    assert row == (dup_label,)                         # add_issues auto-derived it

    as_role("admin")
    with engines["admin"].connect() as conn:
        issue = dict(conn.execute(text("SELECT * FROM verification.issues WHERE issue_id = :i"),
                                   {"i": ids[0]}).mappings().one())
        assert ops._current_db_value(conn, issue) == [-200]     # the 2023 block, not None

        # a legacy issue with the suffix baked into account_label and no db_label (pre-fix rows,
        # and the read-side fallback for any future caller that still skips db_label)
        legacy = {**issue, "db_label": None, "column_label": None}
        assert ops._current_db_value(conn, legacy) == [-100, -200]  # honest ambiguity, not None


def test_normalize_column_label_strips_camp_run_period_annotations():
    # camp_run annotates column_label with the period/block to satisfy ux_vissues_active_cell
    # (forms observed in verification.issues, 2026-09-26) — report_lines.col_label never has them.
    n = ops._normalize_column_label
    assert n("[Q1-2016] 열=자본 [member] (총계)") == "자본 [member]"
    assert n("[FY2016] 열=자본 [member] (총계); 세부 자기주식처분이익 56,151,398 / 자기주식 1") \
        == "자본 [member]"
    assert n("열=자본 [member] | 구간=2016.01.01~2016.12.31") == "자본 [member]"
    assert n("열=자본 [member] (기초자본(2015-12-31) 블록)") == "자본 [member]"
    assert n("열=자본>자본 합계 (2018기 구간)") == "자본>자본 합계"
    assert n("자본>자본 합계 (2014.01.01~2014.06.30 비교분기 블록)") == "자본>자본 합계"
    assert n("자본|2016-03-31(Q1비교표시)") == "자본"
    assert n("자본자본 합계 @ 2016.12.31 (기말자본)") == "자본자본 합계"
    # genuine column names that end in a parenthesis are not rewritten
    assert n("미처분이익잉여금(미처리결손금)") is None
    assert n("기타포괄손익누계액(지배기업의 소유주에게 귀속되는 자본)") is None
    assert n("자본 합계") is None
    assert n(None) is None


def test_recheck_sce_annotated_column_label_and_period_blocks(engines, as_role):
    # 2026-09-26 batch #24: 20 fixed period_misassign SCE issues were reopened although the DB
    # was already right — (a) column_label carried camp_run's block annotation so the lookup
    # returned None, and (b) where it did match, a bare value array could not show that the
    # value now sat in the correct period block (롯데케미칼 20160816002306 #84430).
    rows = [  # (row_order, label, col_label, value)
        (200, "비지배지분의 취득", "자본 [member]", -64),
        (201, "비지배지분의 취득", "자본 [member]>비지배지분 [member]", -57),
        (202, "기말자본 (기말) (2015-12-31)", "자본 [member]", 1000),
        (203, "비지배지분의 취득", "자본 [member]", -99),
        (204, "기말자본 (기말) (2014-12-31)", "자본 [member]", 900),
        (205, "유상증자", "지배기업의 소유주에게 귀속되는 자본>자본 합계", 7),
        (206, "유상증자", "비지배지분>자본 합계", 3),
        (207, "자기주식", "자본>자본 합계", 5),
    ]
    for ro, lbl, cl, v in rows:
        _admin_sql(engines, "INSERT INTO report_lines (corp_code, rcept_no, report_fiscal_year, "
                   "report_fiscal_period, statement, basis, label_raw, col_label, value_won, "
                   "row_order, col_index) VALUES (:c, :r, 2024, 'FY', 'SCE', 'separate', "
                   ":l, :cl, :v, :ro, 0)",
                   {"c": CORP, "r": R2, "l": lbl, "cl": cl, "v": v, "ro": ro})
    base = {"rcept_no": R2, "basis": "separate", "statement": "SCE", "db_label": None}
    as_role("admin")
    with engines["admin"].connect() as conn:
        def issue(label, col):
            return {**base, "account_label": label, "column_label": col}

        blk = issue("비지배지분의 취득", "열=자본 [member] (기초자본(2014-12-31) 블록)")
        assert ops._current_db_value(conn, blk) == [-64, -99]
        assert ops._current_db_blocks(conn, blk) == ["-64 (~2015-12-31 블록)",
                                                     "-99 (~2014-12-31 블록)"]
        assert ops._current_db_value(conn, issue("비지배지분의 취득",
                                                 "[FY2016] 열=자본 [member] (총계)")) == [-64, -99]
        # leaf-only column name resolves when it names exactly one DB column ...
        assert ops._current_db_value(conn, issue("자기주식", "자본 합계")) == [5]
        # ... and stays None when ambiguous (never guesses a column)
        assert ops._current_db_value(conn, issue("유상증자", "자본 합계")) is None
        assert ops._current_db_blocks(conn, issue("유상증자", "자본 합계")) is None
        # non-SCE issues get no block view
        assert ops._current_db_blocks(conn, {**blk, "statement": "IS"}) is None


def test_recheck_xbrl_tax_expense_label_resolves_by_concept(engines, as_role):
    # 2026-09-26 missing_row batch: 8 reopened issues (엘앤에프·한화엔진·대한광통신) named the
    # printed label '법인세비용'/'법인세비용(수익)', but XBRL filings store the row under the
    # taxonomy label '법인세비용, 계속영업' — the exact lookup gave None although the value was right.
    rows = [  # (basis, label, source_ref, value)
        ("consolidated", "법인세비용차감전순이익(손실)", "IS_consolidated/ProfitLossBeforeTax", -80),
        ("consolidated", "법인세비용, 계속영업",
         "IS_consolidated/IncomeTaxExpenseContinuingOperations", -32),
        ("separate", "법인세비용(수익)", "IS_separate/IncomeTaxExpenseContinuingOperations", 39),
    ]
    for ro, (basis, lbl, ref, v) in enumerate(rows, start=300):
        _admin_sql(engines, "INSERT INTO report_lines (corp_code, rcept_no, report_fiscal_year, "
                   "report_fiscal_period, statement, basis, label_raw, source_ref, value_won, "
                   "row_order, col_index) VALUES (:c, :r, 2024, 'FY', 'IS', :b, :l, :sr, :v, :ro, 0)",
                   {"c": CORP, "r": R2, "b": basis, "l": lbl, "sr": ref, "v": v, "ro": ro})
    base = {"rcept_no": R2, "statement": "IS", "db_label": None, "column_label": None}
    as_role("admin")
    with engines["admin"].connect() as conn:
        def value(basis, label, statement="IS"):
            return ops._current_db_value(conn, {**base, "basis": basis, "account_label": label,
                                                "statement": statement})

        assert value("consolidated", "법인세비용") == [-32]
        assert value("consolidated", "법인세비용(수익)") == [-32]
        assert value("consolidated", "계속영업 법인세비용") == [-32]
        assert value("consolidated", "법인세비용", statement="CIS") == [-32]
        # an existing printed label is still matched exactly, never redirected
        assert value("separate", "법인세비용(수익)") == [39]
        # non-tax labels and the pre-tax line get no fallback
        assert value("consolidated", "법인세비용차감전순이익") is None
        assert value("consolidated", "당기순이익") is None


def test_no_fix_release_is_withdrawn_and_not_registered_again(engines, as_role, monkeypatch):
    # 2026-10-03 (지엘팜텍 #86707~#86709, batch #93): fix released three issues as a source
    # defect, but that conclusion only lived in free-text evidence — verify never withdrew
    # them, they sat `open` in fix_queue, and the reviewer registered the same cells again,
    # so both sides re-investigated them. Now a `--verdict no_fix` release is withdrawn by the
    # verify runner with no model run, and the cell cannot be registered again while its DB
    # value is unchanged.
    _admin_sql(engines, "UPDATE verification.issues SET status = 'closed' "
               "WHERE rcept_no = :r AND status <> 'closed'", {"r": R1})
    _admin_sql(engines, "UPDATE verification.progress SET status = 'pending', claimed_by = NULL, "
               "lease_until = NULL WHERE corp_code = :c", {"c": CORP})
    cell = {"basis": "consolidated", "statement": "BS", "account_label": "자산총계",
            "db_value": 100, "source_value": 90, "source_value_raw": "90", "source_unit": "원",
            "error_type": "value_mismatch", "evidence": "원문 90, DB 100"}

    as_role("verify")
    assert ops.claim(SLOT) == SLOT
    [issue_id] = ops.add_issues(R1, [cell])
    ops.done()

    as_role("fix")
    monkeypatch.setattr(ops, "require_clean_pushed_head", lambda: "feedbee")
    b = ops.batch_new("value_mismatch", "test no_fix release", [issue_id], "R_NOFIX")
    with pytest.raises(VqError, match="verdict"):
        ops.batch_mark_fixed(b["batch_id"], exclude=[issue_id], exclude_note="원문결함")
    with pytest.raises(VqError, match="--exclude"):
        ops.batch_mark_fixed(b["batch_id"], verdict="no_fix")      # #109: would fix everything
    with pytest.raises(VqError, match="fixing 이슈가 아니다"):
        ops.batch_mark_fixed(b["batch_id"], exclude=[issue_id + 999999], verdict="no_fix")
    res = ops.batch_mark_fixed(b["batch_id"], exclude=[issue_id], verdict="defer",
                               exclude_note="mixed batch: release only", release_only=True)
    assert res["released"] == [issue_id] and res["fixed"] == []
    with ops._Tx(evidence="re-take for test") as c:
        c.execute(text("UPDATE verification.issues SET status = 'fixing' WHERE issue_id = :i"),
                  {"i": issue_id})
    res = ops.batch_mark_fixed(b["batch_id"], exclude=[issue_id], verdict="no_fix",
                               exclude_note="원문 3개월≠누적, DB 는 누적열 정확 전사")
    assert res["released"] == [issue_id]
    ops.batch_set(b["batch_id"], status="done")
    q = ops.fix_queue()
    assert q["pending_withdraw"] == 1
    assert issue_id not in [i["issue_id"] for i in ops.issues_of_type("value_mismatch")]
    b2 = ops.batch_new("value_mismatch", "sweep must skip a no_fix release", None)
    row = _admin_sql(engines, "SELECT status, fix_batch_id FROM verification.issues "
                     "WHERE issue_id = :i", {"i": issue_id})[0]
    assert row == ("open", None)
    ops.batch_set(b2["batch_id"], status="abandoned")

    as_role("verify")
    assert [w[0] for w in ops.withdraw_released(dry_run=True)["withdrawn"]] == [issue_id]
    res = ops.withdraw_released()
    assert res["withdrawn"] == [issue_id]
    assert R1 in res["passed_filings"]                # no reload since → no model re-check
    ev = _admin_sql(engines, "SELECT evidence FROM verification.issue_events WHERE issue_id = :i "
                    "ORDER BY event_id DESC LIMIT 1", {"i": issue_id})[0][0]
    assert ev.startswith(ops.WITHDRAWN_NO_FIX_PREFIX) and "누적열 정확 전사" in ev
    assert ops.withdraw_released()["withdrawn"] == []  # idempotent
    with pytest.raises(VqError, match="태그 없는"):
        ops.withdraw_released(ids=[issue_id])           # already closed, not an untagged release

    as_role("fix")
    assert ops.fix_queue()["pending_withdraw"] == 0

    as_role("verify")
    assert ops.claim(SLOT) == SLOT
    assert issue_id in [i["issue_id"] for i in ops.slot_detail(SLOT)["no_fix_cells"]]
    suppressed: list = []
    assert ops.add_issues(R1, [cell], suppressed) == []
    assert suppressed[0]["prior_issue_id"] == issue_id
    # a changed DB value is a new observation, not the concluded one
    new_ids = ops.add_issues(R1, [{**cell, "db_value": 101}], suppressed)
    assert len(new_ids) == 1 and len(suppressed) == 1
    ops.transition(new_ids[0], "closed", "[withdrawn] test cleanup")
    ops.done()


def test_add_issues_skips_active_cells_numbers_repeats_and_drops_foreign_units(engines, as_role):
    # 2026-10-09: a duplicate key used to roll back the whole submission (unique index), so the
    # outcome depended on how the model retried. Now: an active issue on the cell -> skipped and
    # reported; the same label twice in one submission -> ' (#2)'; a foreign presentation unit
    # ('천 USD') would violate the source_unit CHECK -> moved into evidence.
    _admin_sql(engines, "UPDATE verification.issues SET status = 'closed' "
               "WHERE rcept_no = :r AND status <> 'closed'", {"r": R1})
    _admin_sql(engines, "UPDATE verification.progress SET status = 'pending', claimed_by = NULL, "
               "lease_until = NULL WHERE corp_code = :c", {"c": CORP})
    cell = {"basis": "consolidated", "statement": "CF", "account_label": "이자수취",
            "db_value": 5, "source_value": 6, "source_value_raw": "6", "source_unit": "천 USD",
            "error_type": "value_mismatch", "evidence": "원문 6"}
    as_role("verify")
    assert ops.claim(SLOT) == SLOT
    ids = ops.add_issues(R1, [cell, dict(cell, db_value=7)])
    assert len(ids) == 2
    rows = _admin_sql(engines, "SELECT account_label, source_unit, evidence FROM verification.issues "
                      "WHERE issue_id = ANY(:i) ORDER BY issue_id", {"i": ids})
    assert [r[0] for r in rows] == ["이자수취", "이자수취 (#2)"]
    assert rows[0][1] is None and rows[0][2].startswith("표시통화 천 USD")
    already: list = []
    assert ops.add_issues(R1, [cell], None, already) == []
    assert already[0]["issue_id"] == ids[0]
    ops.done()


def test_identity_command_counts_terms_and_tolerance(capsys):
    # 00145914 2019Q3: a reviewer judged this closed by mental arithmetic; 4 non-zero terms ->
    # tolerance 2 won, difference 3 won -> not closed
    import importlib.util, sys as _sys
    from pathlib import Path as _P
    spec = importlib.util.spec_from_file_location("vq_cli", _P(__file__).resolve().parents[2] / "scripts" / "vq.py")
    vq_cli = importlib.util.module_from_spec(spec); spec.loader.exec_module(vq_cli)
    vq_cli.main(["identity", "--terms", "31,628,250,236;(4,271,088,439);(2,465,456,040)",
                 "--total", "24,891,705,760", "--unit", "원"])
    out = json.loads(capsys.readouterr().out)
    assert out["terms"] == 4 and out["tolerance"] == 2 and out["closed"] is False


def test_issue_id_lists_can_come_from_a_file(tmp_path):
    import importlib.util
    from pathlib import Path as _P
    spec = importlib.util.spec_from_file_location("vq_cli_ids", _P(__file__).resolve().parents[2] / "scripts" / "vq.py")
    vq_cli = importlib.util.module_from_spec(spec); spec.loader.exec_module(vq_cli)
    f = tmp_path / "ids.txt"
    f.write_text("1,2\n3 4\n", encoding="utf-8")
    assert vq_cli._issue_ids(None, str(f), "issues") == [1, 2, 3, 4]
    assert vq_cli._issue_ids("5,6", None, "issues") == [5, 6]
    assert vq_cli._issue_ids(None, None, "issues") is None
    f.write_text("\n", encoding="utf-8")
    # an empty file must not turn into "every unassigned issue"
    for bad in ((None, str(f)), ("", None), ("1", str(f))):
        with pytest.raises(vq_cli.VqError):
            vq_cli._issue_ids(*bad, "issues")


def test_zero_row_filing_with_active_missing_row_takes_no_duplicate(monkeypatch):
    # 2026-10-10 run 3703: 'whole filing not loaded' registered twice under different first-row
    # labels on a zero-row filing. The guard is in add_issues; this checks its SQL shape only.
    import inspect
    src = inspect.getsource(ops.add_issues)
    assert "zero_row_dup" in src and "NOT EXISTS (SELECT 1 FROM report_lines" in src


def test_scope_issues_stay_out_of_report_fix_queue_and_batches(engines, as_role):
    """A biz issue of the same error type must not be swept into a report batch (its filing would
    be reloaded by the report path), and the other way round."""
    as_role("admin")
    ops.init_era("2015+")
    assert ops.init_scope_era("biz", "2015+")["new_filings"] == 2
    assert ops.init_scope_era("biz", "2015+")["new_filings"] == 0           # idempotent
    _admin_sql(engines, """
        INSERT INTO verification.issues (corp_code, fiscal_year, fiscal_period, rcept_no, scope,
            basis, statement, account_label, error_type)
        VALUES (:c, 2024, 'FY', :r, 'report', 'consolidated', 'BS', 'scopetest 자산', 'value_mismatch')""",
               {"c": CORP, "r": R1})
    _admin_sql(engines, """
        INSERT INTO verification.issues (corp_code, fiscal_year, fiscal_period, rcept_no, scope,
            table_ref, statement, account_label, error_type)
        VALUES (:c, 2024, 'FY', :r, 'biz', '3', 'BIZ', 'scopetest 행', 'value_mismatch')""",
               {"c": CORP, "r": R1})

    as_role("fix")
    assert {g["error_type"]: g["n_issues"] for g in ops.fix_queue("biz")["groups"]} == {"value_mismatch": 1}
    biz = ops.batch_new("value_mismatch", "biz batch", None, scope="biz")
    assert biz["issues"] == 1
    rep = ops.batch_new("value_mismatch", "report batch", None)
    labels = _admin_sql(engines, "SELECT scope, account_label FROM verification.issues "
                                 "WHERE fix_batch_id = :b", {"b": rep["batch_id"]})
    assert all(s == "report" for s, _ in labels) and ("report", "scopetest 자산") in labels
    assert _admin_sql(engines, "SELECT scope FROM verification.fix_batches WHERE batch_id = :b",
                      {"b": biz["batch_id"]}) == [("biz",)]
    # an explicit id list is also confined to the batch's scope
    other = ops.batch_new("value_mismatch", "ids", [i for (i,) in _admin_sql(
        engines, "SELECT issue_id FROM verification.issues WHERE scope = 'biz'")], scope="report")
    assert other["issues"] == 0


def test_inactive_corp_is_never_reloaded(engines, as_role, monkeypatch):
    """2026-12-26: a fix batch wrote back the purged rows of delisted corps. Kept out at add time and at reload time."""
    monkeypatch.setattr(ops, "require_clean_pushed_head", lambda: "c0ffee")
    calls = []
    monkeypatch.setattr(ops, "_reload_rcept", lambda r, reason, use_sd=False: (calls.append(r), ("done", None))[1])
    as_role("fix")
    bid = ops.batch_new("value_mismatch", "inactive guard", [], "R_INACT")["batch_id"]
    assert ops.batch_add_targets(bid, [R1]) == 1                    # active: accepted
    _admin_sql(engines, "UPDATE corporations SET is_active = false WHERE corp_code = :c", {"c": CORP})
    try:
        assert ops.batch_add_targets(bid, [R2]) == 0                # inactive: refused
        res = ops.batch_reload(bid)                                 # R1 became inactive after it was added
        assert (res["targets"], res["skipped_inactive"], calls) == (0, 1, [])
        assert _admin_sql(engines, "SELECT status FROM verification.batch_targets WHERE batch_id = :b",
                          {"b": bid}) == [("failed",)]
    finally:
        _admin_sql(engines, "UPDATE corporations SET is_active = true WHERE corp_code = :c", {"c": CORP})


def test_grouped_session_finishes_every_slot_on_its_own(engines, as_role, tmp_path, monkeypatch):
    """One session, several slots of a company: each slot keeps its own result and a share of the cost, and a
    broken session costs one failure, not one per slot."""
    monkeypatch.setenv("TJ_RUNNER_COSTS", str(tmp_path / "runs.jsonl"))
    _admin_sql(engines, "INSERT INTO verification.kv (key, value) VALUES ('machine.gate', 'off') "
               "ON CONFLICT (key) DO UPDATE SET value = 'off'")
    for i, fp in enumerate(("Q1", "H1", "Q3")):
        _admin_sql(engines, "INSERT INTO filings (rcept_no, corp_code, report_type, fiscal_year, fiscal_period, "
                   "is_amendment, filed_at, report_nm) VALUES (:r, :c, 'quarter', 2023, :p, false, '2023-06-01', 'x')",
                   {"r": f"2998010100001{i}", "c": CORP, "p": fp})
    as_role("admin")
    ops.init_era("2015+")
    _admin_sql(engines, "UPDATE verification.progress SET status = 'blocked' WHERE corp_code = :c AND "
               "fiscal_year <> 2023", {"c": CORP})
    as_role("verify")
    monkeypatch.setattr(ops, "sync_if_stale", lambda hours=6: None)
    lead = ops.claim(Slot(CORP, 2023, "Q3"))
    more = runner.group_members(lead, 4)
    assert [m["slot"] for m in more] == [f"{CORP}:2023:H1", f"{CORP}:2023:Q1"]
    slots = [lead] + [Slot.parse(m["slot"]) for m in more]
    ids = [runner.start(s, "haiku") for s in slots]
    ops.done(slots[0])                      # handed back before the session timed out in the second slot
    log = _fake_log(tmp_path, "g.json", {"type": "result", "num_turns": 9, "total_cost_usd": 0.09, "result": "",
                                         "usage": {"input_tokens": 30, "output_tokens": 9}})
    res = runner.finish_group(ids, log, 124)
    assert [r["outcome"] for r in res] == ["deferred", "timeout", "not_reached"]
    assert not any(r["stop"] for r in res)
    rows = _admin_sql(engines, "SELECT p.retry_count, p.status, r.cost_usd::float, r.exit_code FROM "
                      "verification.runner_runs r JOIN verification.progress p USING (corp_code, fiscal_year, "
                      "fiscal_period) WHERE r.run_id = ANY(:i) ORDER BY r.run_id", {"i": ids})
    assert rows == [(0, "pending", 0.03, 124), (1, "pending", 0.03, 124), (0, "pending", 0.03, None)]
