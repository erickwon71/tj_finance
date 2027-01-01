"""Unattended fix operation (scripts/fix_lib.sh, fix_runner.sh, reload_worker.sh, ops_status.sh).

The shell functions are run in a bash subprocess against fixture JSON and a temp orders directory: no database, no model.
NOTIFY is pointed at a stub so a test can never send a real Telegram message.
Run: pytest tests/test_fix_lib.py
"""
from __future__ import annotations

import json
import os
import subprocess
import textwrap
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
LIB = ROOT / "scripts" / "fix_lib.sh"


def sh(snippet: str, tmp_path: Path, env: dict | None = None) -> str:
    e = {**os.environ, "FIX_ORDERS_DIR": str(tmp_path / "orders"), "NOTIFY": str(tmp_path / "no_such_notify.sh"), **(env or {})}
    r = subprocess.run(["bash", "-c", f'. "{LIB}"\n{snippet}'], capture_output=True, text=True, env=e, cwd=ROOT)
    assert r.returncode in (0, 1), r.stderr
    return r.stdout.strip() + ("" if r.returncode == 0 else f"|rc={r.returncode}")


def order(tmp_path: Path, name: str, front: str, body: str = "do it") -> Path:
    d = tmp_path / "orders" / "pending"
    d.mkdir(parents=True, exist_ok=True)
    f = d / name
    f.write_text(f"---\n{front}\n---\n{body}\n", encoding="utf-8")
    return f


# ---- orders -----------------------------------------------------------------------------------------------------------

def test_order_field(tmp_path):
    f = order(tmp_path, "0001_a.md", "title: R440 구현\nmodel: opus\nafter_batch_done: 420\nnight_exempt: true")
    assert sh(f'order_field "{f}" model', tmp_path) == "opus"
    assert sh(f'order_field "{f}" after_batch_done', tmp_path) == "420"
    assert sh(f'order_field "{f}" title', tmp_path) == "R440 구현"
    assert sh(f'order_field "{f}" missing', tmp_path) == ""


def test_order_field_ignores_body_lines(tmp_path):
    f = order(tmp_path, "0001_a.md", "title: x", body="model: opus")
    assert sh(f'order_field "{f}" model', tmp_path) == ""


def test_pick_order_respects_batch_condition_and_number_order(tmp_path):
    order(tmp_path, "0001_wait.md", "title: waits\nafter_batch_done: 420")
    order(tmp_path, "0002_free.md", "title: free")
    stub = 'batch_status() { case "$1" in 420) echo reloading;; *) echo "";; esac; }\n'
    assert sh(stub + "basename \"$(pick_order)\"", tmp_path) == "0002_free.md"
    stub_done = 'batch_status() { echo done; }\n'
    assert sh(stub_done + "basename \"$(pick_order)\"", tmp_path) == "0001_wait.md"
    # an unknown status (lookup failed, no such batch) is not "finished": the order keeps waiting
    stub_unknown = 'batch_status() { echo ""; }\n'
    assert sh(stub_unknown + "basename \"$(pick_order)\"", tmp_path) == "0002_free.md"


def test_batch_status_does_not_depend_on_the_scope_and_fails_closed(tmp_path):
    order(tmp_path, "0001_wait.md", "title: waits\nafter_batch_done: 999")
    f = tmp_path / "orders" / "pending" / "0001_wait.md"
    down = 'fake() { return 1; }; VQ=(fake)\n'
    reloading = """fake() { [ "$1 $2 $3" = "batch status 999" ] && echo '{"scope":"report","status":"reloading"}'; }; VQ=(fake)\n"""
    for stub in (down, reloading):
        assert sh(stub + f'order_ready "{f}" && echo ready || echo waits', tmp_path) == "waits"
    assert sh(reloading.replace("reloading", "done") + f'order_ready "{f}" && echo ready || echo waits', tmp_path) == "ready"


def test_pick_order_none(tmp_path):
    (tmp_path / "orders" / "pending").mkdir(parents=True)
    assert sh("pick_order", tmp_path).endswith("rc=1")


def test_move_order_appends_result_and_moves(tmp_path):
    f = order(tmp_path, "0001_a.md", "title: x")
    dest = sh(f'move_order "{f}" done "ok abc1234"', tmp_path)
    assert dest == str(tmp_path / "orders" / "done" / "0001_a.md")
    assert not f.exists()
    assert "결과(done" in Path(dest).read_text(encoding="utf-8") and "ok abc1234" in Path(dest).read_text(encoding="utf-8")


# ---- clock ------------------------------------------------------------------------------------------------------------

# ---- queue JSON -------------------------------------------------------------------------------------------------------

def b(batch_id, scope, status, n_to_reload=0, n_fixing=0, n_answered=0):
    return {"batch_id": batch_id, "scope": scope, "status": status, "n_to_reload": n_to_reload, "n_fixing": n_fixing, "n_answered": n_answered}


Q = {
    "batches": [
        b(1, "note", "reloading", 5000),             # inside the pre-approved range
        b(2, "note", "reloading", 83000),            # too big, no decision
        b(3, "note", "reloading", 83000),            # too big but the user answered A
        b(4, "report", "reloading", 1500),           # report >= 1,000
        b(5, "report", "reloading", 300),            # report < 1,000
        b(6, "biz", "reloading", 20000),             # exactly the limit
        b(7, "note", "reloading", 0, 0),             # reload over, nothing to mark
        b(8, "note", "reloading", 0, 12),            # reload over, issues to mark
        b(9, "note", "waiting_decision", 0, 3, 1),   # answered decision
        b(10, "note", "open", 400),                  # not reloading
        b(11, "note", "reloading", 30000),           # too big, decision answered B
    ],
    "decisions": [
        {"decision_id": 21, "batch_id": 3, "status": "answered", "answer_key": "A"},
        {"decision_id": 22, "batch_id": 11, "status": "answered", "answer_key": "B"},
        {"decision_id": 23, "batch_id": 2, "status": "pending", "answer_key": None},
    ],
}


def ids(fn, tmp_path, env=None):
    out = sh(f"{fn} '{json.dumps(Q)}' | tr '\\n' ' '", tmp_path, env)
    return [int(x) for x in out.split()]


def test_approved_batches(tmp_path):
    assert ids("approved_batch_ids", tmp_path) == [1, 3, 5, 6]


def test_pick_reload_batch_is_lowest_id(tmp_path):
    assert sh(f"pick_reload_batch '{json.dumps(Q)}'", tmp_path) == "1"


def test_approved_limit_is_configurable(tmp_path):
    assert ids("approved_batch_ids", tmp_path, {"FIX_APPROVED_RELOAD_MAX": "1000"}) == [3, 5]


def test_finish_and_answered_ids(tmp_path):
    assert ids("finish_done_only_ids", tmp_path) == [7]
    assert ids("finish_with_fixing_ids", tmp_path) == [8]
    assert ids("answered_batch_ids", tmp_path) == [9]


def test_finished_reload_with_failed_filings_needs_a_session(tmp_path):
    q = json.dumps({"batches": [{**b(1, "note", "reloading"), "n_failed": 126}, b(2, "note", "reloading")], "decisions": []})
    assert sh(f"finish_done_only_ids '{q}'", tmp_path) == "2"
    assert sh(f"finish_with_fixing_ids '{q}'", tmp_path) == "1"


def test_a_finished_batch_waits_only_for_its_own_reload(tmp_path):
    # 2026-12-28: batches 513 and 515 stayed open for 14 hours because batch 519 was reloading
    fake = "reload_argvs() { echo '/x/Python scripts/vq.py batch reload 519 --sd'; }\n"
    assert sh(fake + "printf '513\\n519\\n51\\n' | without_reloading", tmp_path).split() == ["513", "51"]
    assert sh("reload_argvs() { :; }\nprintf '513\\n519\\n' | without_reloading", tmp_path).split() == ["513", "519"]
    runner = (ROOT / "scripts" / "fix_runner.sh").read_text(encoding="utf-8")
    assert "if ! reload_running" not in runner and runner.count("| without_reloading |") == 2


def test_queue_json_fails_when_one_scope_cannot_be_read(tmp_path):
    ok = """fake() { echo '{"batches":[],"groups":[{"error_type":"missing_row","n_issues":3}],"decisions":[]}'; }; VQ=(fake)\n"""
    out = json.loads(sh(ok + "queue_json", tmp_path))
    assert [g["scope"] for g in out["groups"]] == ["report", "note", "biz"]
    half = """fake() { case "$*" in *biz*) return 1;; *) echo '{"batches":[],"groups":[],"decisions":[]}';; esac; }; VQ=(fake)\n"""
    assert sh(half + "queue_json", tmp_path) == "|rc=1"


def test_new_groups_cover_every_scope_statements_first(tmp_path):
    q = json.dumps({"groups": [
        {"scope": "note", "error_type": "extra_row", "n_issues": 939}, {"scope": "note", "error_type": "missing_row", "n_issues": 2000},
        {"scope": "biz", "error_type": "value_mismatch", "n_issues": 5}, {"scope": "report", "error_type": "sign_flip", "n_issues": 1},
        {"scope": "report", "error_type": "empty", "n_issues": 0}]})
    assert sh(f"new_groups '{q}'", tmp_path).splitlines() == [
        "report sign_flip 1", "biz value_mismatch 5", "note missing_row 2000", "note extra_row 939"]


def test_blocked_job_is_skipped_until_it_expires(tmp_path):
    d = tmp_path / "state"
    sh(f'block_job "{d}" new:note:extra_row "FIX_RESULT: blocked 원인 미확정"', tmp_path)
    q = f'job_blocked "{d}" %s && echo blocked || echo free'
    assert sh(q % "new:note:extra_row", tmp_path) == "blocked"
    assert sh(q % "new:note:extra_table", tmp_path) == "free"
    assert sh(q % "new:note:extra_row", tmp_path, {"FIX_BLOCK_HOURS": "-1"}) == "free"
    sh(f'block_job "{d}" finish:7 x', tmp_path)
    assert sh(f"printf '7\\n8\\n' | first_free '{d}' finish", tmp_path) == "8"
    assert sh(f"printf '7\\n' | first_free '{d}' finish", tmp_path) == "|rc=1"


# ---- git lock ---------------------------------------------------------------------------------------------------------

def test_dead_lock_is_removed_and_a_live_one_kept(tmp_path):
    lib = f'. "{ROOT}/scripts/git_lock_lib.sh"; cd "{tmp_path}"\n'
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    lock = tmp_path / ".git" / "index.lock"
    lock.touch()
    assert sh(lib + "clear_dead_lock 1 0 && echo gone || echo kept", tmp_path) == "kept"      # fresh: maybe a live git
    old = lock.stat().st_mtime - 600
    os.utime(lock, (old, old))
    with open(lock):                                                                         # somebody holds it open
        assert sh(lib + "clear_dead_lock 1 0 && echo gone || echo kept", tmp_path) == "kept"
    assert sh(lib + "clear_dead_lock 1 0", tmp_path).count("제거") == 1
    assert not lock.exists()


def test_machine_daemon_waits_instead_of_exiting_and_reports_a_problem_once(tmp_path):
    text = (ROOT / "scripts" / "machine_daemon.sh").read_text(encoding="utf-8")
    assert "exit 3" not in text and "source-check" in text and "withdraw-released" in text
    fn = text[text.index('PROBLEMS=" "'):text.index("# Start the verify runner when model work")]
    out = sh('notify() { echo "$1"; }\n' + fn + "notify_once a m1; notify_once a m1; notify_once b m2; clear_problem a; notify_once a m3", tmp_path)
    assert out.splitlines() == ["m1", "m2", "m3"]


def test_fail_count(tmp_path):
    f = tmp_path / "fails"
    assert sh(f'fail_count "{f}" fail', tmp_path) == "1"
    assert sh(f'fail_count "{f}" fail', tmp_path) == "2"
    assert sh(f'fail_count "{f}" ok', tmp_path) == "0"
    assert sh(f'fail_count "{f}" fail', tmp_path) == "1"


# ---- scripts ----------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("name", ["fix_lib.sh", "git_lock_lib.sh", "fix_runner.sh", "reload_worker.sh", "ops_status.sh", "machine_daemon.sh", "verify_runner.sh"])
def test_scripts_parse(name):
    assert subprocess.run(["bash", "-n", str(ROOT / "scripts" / name)], capture_output=True).returncode == 0


@pytest.mark.parametrize("name", ["fix_runner.sh", "reload_worker.sh", "ops_status.sh"])
def test_scripts_never_call_telegram_directly(name):
    text = (ROOT / "scripts" / name).read_text(encoding="utf-8")
    # only through the NOTIFY variable (set from ~/.claude/notify/telegram.sh); no literal call
    code = [l for l in text.splitlines() if not l.lstrip().startswith("#")]
    assert not any("telegram.sh" in l and "NOTIFY=" not in l and "Bash(*telegram.sh*)" not in l for l in code)


def test_reload_worker_reads_sd_mirror():
    text = (ROOT / "scripts" / "reload_worker.sh").read_text(encoding="utf-8")
    code = [l for l in text.splitlines() if not l.lstrip().startswith("#")]
    assert any('batch reload "$id" --sd' in l for l in code)


def test_fix_runner_denies_dangerous_tools():
    text = (ROOT / "scripts" / "fix_runner.sh").read_text(encoding="utf-8")
    for needle in ["git push --force", "git push -f", "psql", "dropdb", "rm -rf", "telegram.sh", "raw_report", "vq.py batch reload"]:
        assert needle in text.split("DISALLOWED_TOOLS=(")[1].split(")\n")[0], needle
    assert "--permission-mode dontAsk" in text


def test_ops_status_is_read_only():
    import re
    text = (ROOT / "scripts" / "ops_status.sh").read_text(encoding="utf-8")
    # no vq.py write subcommand is called (a mere mention in an echo text is fine)
    assert not re.search(r'"\$\{VQ\[@\]\}"\s+(batch|decision\s+answer|ask|close|reopen|withdraw|admin|pass|issue)\b', text)
    for bad in ["git commit", "git push", "psql", "mkdir", "touch ", "rm ", "mv "]:
        assert bad not in text, bad


def test_reload_worker_waits_while_another_reload_runs():
    text = (ROOT / "scripts" / "reload_worker.sh").read_text(encoding="utf-8")
    assert text.index("reload_running") < text.index("batch reload \"$id\"")
    assert "STOP_RELOAD" in text and "--ff-only" in text


def test_reload_running_sees_a_process(tmp_path):
    # a harmless process whose command line looks like the real reload: <python> scripts/vq.py batch reload <id>
    p = subprocess.Popen(["bash", "-c", "exec -a '/x/.venv/bin/python scripts/vq.py batch reload 9999' sleep 5"])
    try:
        for _ in range(20):
            if sh("reload_running && echo yes || echo no", tmp_path) == "yes":
                break
            subprocess.run(["sleep", "0.1"])
        assert sh("reload_running && echo yes || echo no", tmp_path) == "yes"
    finally:
        p.kill()
        p.wait()


def test_reload_running_ignores_a_fix_session_that_only_mentions_the_command(tmp_path):
    # The fix session's `claude -p` prompt lists "scripts/vq.py batch reload:*" in its allow list.
    # That text is an argument, not a running reload, so the guard must not see it (it made the reload worker wait forever).
    p = subprocess.Popen(["bash", "-c", "exec -a 'claude -p prompt Bash(/x/.venv/bin/python scripts/vq.py batch reload:*) more' sleep 5"])
    try:
        for _ in range(20):
            subprocess.run(["sleep", "0.1"])
        assert _matches_pid("RELOAD_PROC_PATTERN", p.pid, tmp_path) == "no"
    finally:
        p.kill()
        p.wait()


def _matches_pid(pattern_var: str, pid: int, tmp_path: Path) -> str:
    # Only this test's own process counts: the real machine may run a fix runner or reload at the same time.
    return sh(f'pgrep -f "${pattern_var}" | grep -qx {pid} && echo yes || echo no', tmp_path)


def test_fix_runner_status_ignores_a_fix_session_that_names_the_runner(tmp_path):
    # The fix session's `claude -p` prompt names "scripts/fix_runner.sh", so a substring match reported the runner as running
    # while it was stopped. Only the runner's own `bash scripts/fix_runner.sh` process may count.
    p = subprocess.Popen(["bash", "-c", "exec -a 'claude -p prompt names scripts/fix_runner.sh in text' sleep 5"])
    try:
        for _ in range(20):
            subprocess.run(["sleep", "0.1"])
        assert _matches_pid("FIX_RUNNER_PROC_PATTERN", p.pid, tmp_path) == "no"
    finally:
        p.kill()
        p.wait()
    q = subprocess.Popen(["bash", "-c", "exec -a '/bin/bash /x/scripts/fix_runner.sh' sleep 5"])
    try:
        for _ in range(20):
            if _matches_pid("FIX_RUNNER_PROC_PATTERN", q.pid, tmp_path) == "yes":
                break
            subprocess.run(["sleep", "0.1"])
        assert _matches_pid("FIX_RUNNER_PROC_PATTERN", q.pid, tmp_path) == "yes"
    finally:
        q.kill()
        q.wait()


def test_reload_worker_status_ignores_a_session_that_names_the_worker(tmp_path):
    # A process that only names scripts/reload_worker.sh (e.g. a fix session's prompt) must not count as the worker.
    p = subprocess.Popen(["bash", "-c", "exec -a 'claude -p prompt names scripts/reload_worker.sh in text' sleep 5"])
    try:
        for _ in range(20):
            subprocess.run(["sleep", "0.1"])
        assert _matches_pid("RELOAD_WORKER_PROC_PATTERN", p.pid, tmp_path) == "no"
    finally:
        p.kill()
        p.wait()
    q = subprocess.Popen(["bash", "-c", "exec -a '/bin/bash scripts/reload_worker.sh' sleep 5"])
    try:
        for _ in range(20):
            if _matches_pid("RELOAD_WORKER_PROC_PATTERN", q.pid, tmp_path) == "yes":
                break
            subprocess.run(["sleep", "0.1"])
        assert _matches_pid("RELOAD_WORKER_PROC_PATTERN", q.pid, tmp_path) == "yes"
    finally:
        q.kill()
        q.wait()


def test_machine_daemon_status_ignores_a_session_that_names_the_daemon(tmp_path):
    # A process that only names scripts/machine_daemon.sh (e.g. a prompt) must not count as the daemon.
    p = subprocess.Popen(["bash", "-c", "exec -a 'claude -p prompt names scripts/machine_daemon.sh in text' sleep 5"])
    try:
        for _ in range(20):
            subprocess.run(["sleep", "0.1"])
        assert _matches_pid("MACHINE_DAEMON_PROC_PATTERN", p.pid, tmp_path) == "no"
    finally:
        p.kill()
        p.wait()
    q = subprocess.Popen(["bash", "-c", "exec -a '/bin/bash scripts/machine_daemon.sh' sleep 5"])
    try:
        for _ in range(20):
            if _matches_pid("MACHINE_DAEMON_PROC_PATTERN", q.pid, tmp_path) == "yes":
                break
            subprocess.run(["sleep", "0.1"])
        assert _matches_pid("MACHINE_DAEMON_PROC_PATTERN", q.pid, tmp_path) == "yes"
    finally:
        q.kill()
        q.wait()


def test_ops_status_uses_the_machine_daemon_pattern():
    text = (ROOT / "scripts" / "ops_status.sh").read_text(encoding="utf-8")
    assert "MACHINE_DAEMON_PROC_PATTERN" in text
    assert "pgrep -f 'machine_daemon\\.sh'" not in text


def test_ops_status_uses_the_reload_worker_pattern():
    text = (ROOT / "scripts" / "ops_status.sh").read_text(encoding="utf-8")
    assert "RELOAD_WORKER_PROC_PATTERN" in text
    assert "pgrep -f 'scripts/reload_worker\\.sh'" not in text


def test_ops_status_uses_the_fix_runner_pattern():
    text = (ROOT / "scripts" / "ops_status.sh").read_text(encoding="utf-8")
    assert "FIX_RUNNER_PROC_PATTERN" in text
    assert "pgrep -f 'scripts/fix_runner\\.sh'" not in text


def test_ops_status_uses_the_same_reload_pattern():
    text = (ROOT / "scripts" / "ops_status.sh").read_text(encoding="utf-8")
    assert "RELOAD_PROC_PATTERN" in text
    assert "pgrep -fl 'vq\\.py batch reload'" not in text


def test_runner_opens_the_scratch_folder_only():
    """A write to SCRATCH needs --add-dir AND an Edit rule (probe 2026-12-26); scripts run as `python -I`."""
    src = (Path(__file__).resolve().parents[1] / "scripts" / "fix_runner.sh").read_text()
    assert '--add-dir "$SCRATCH"' in src and '"Edit(/$SCRATCH/**)"' in src and '"Bash($PY -I:*)"' in src
    assert "/fix_runner}" in next(ln for ln in src.splitlines() if ln.startswith("SCRATCH="))


# ---- automatic follow-up orders ---------------------------------------------------------------------------------------

DRAFT = "---\ntitle: 당기 변동액 구간 누락\nmodel: fable\nnight_exempt: true\norigin: user\n---\n## 증상과 원문 근거\n표 30\n"


def _file(tmp_path, kind="blocked", src="new:note:extra_row", draft=DRAFT, line="FIX_RESULT: blocked 원인 미확정"):
    d = tmp_path / "followup.md"
    d.write_text(draft or "", encoding="utf-8")
    out = sh(f'file_followup {kind} "{src}" "{d}" opus "{line}" /log.json', tmp_path)
    return Path(out) if "rc=" not in out else None


def test_followup_order_takes_only_title_and_text_from_the_draft(tmp_path):
    f = _file(tmp_path)
    assert f.name == "0001_auto_blocked.md"
    get = lambda k: sh(f'order_field "{f}" {k}', tmp_path)
    assert [get(k) for k in ("title", "model", "origin", "source", "night_exempt")] == [
        "당기 변동액 구간 누락", "opus", "auto", "new:note:extra_row", ""]
    body = f.read_text(encoding="utf-8")
    assert "표 30" in body and "원인 미확정" in body and "fable" not in body


def test_blocked_job_without_a_draft_still_gets_an_order_and_only_one(tmp_path):
    assert _file(tmp_path, draft=None).name == "0001_auto_blocked.md"
    assert _file(tmp_path) is None                                   # one waits already
    sh('move_order "$FIX_ORDERS_DIR/pending/0001_auto_blocked.md" blocked "no"', tmp_path)
    assert _file(tmp_path) is None                                   # the stronger model failed too: no second try
    assert _file(tmp_path, src="new:biz:value_mismatch").name == "0002_auto_blocked.md"


def test_defect_needs_a_title_and_is_filed_once(tmp_path):
    assert _file(tmp_path, kind="defect", draft=None) is None
    assert _file(tmp_path, kind="defect", draft="no front matter") is None
    f = _file(tmp_path, kind="defect")
    sh(f'move_order "{f}" done ok', tmp_path)
    assert _file(tmp_path, kind="defect", src="finish:7") is None


def test_a_timed_out_order_goes_back_to_pending_once(tmp_path):
    f = order(tmp_path, "0007_x.md", "title: x\nmodel: opus\norigin: auto")
    can = lambda p, rc=124, out="fail": sh(f'can_resume_order "{p}" {rc} {out} && echo yes || echo no', tmp_path)
    assert can(f) == "yes" and can(f, rc=1) == "no" and can(f, out="blocked") == "no" and can("") == "no"
    sh(f'requeue_order "{f}" /x/a.patch /tmp/s', tmp_path)
    assert f.exists() and not f.with_name("0007_x.md.tmp").exists()
    assert [sh(f'order_field "{f}" {k}', tmp_path) for k in ("resumed", "model", "origin", "title")] == ["1", "opus", "auto", "x"]
    text = f.read_text(encoding="utf-8")
    assert "/x/a.patch" in text and "/tmp/s/order_0007/progress.md" in text and "do it" in text
    assert can(f) == "no"                                                     # the second timeout ends in blocked/


def test_an_order_without_front_matter_can_be_marked_resumed(tmp_path):
    f = order(tmp_path, "0008_y.md", "title: y")
    f.write_text("plain order\n", encoding="utf-8")
    sh(f'requeue_order "{f}" "" /tmp/s', tmp_path)
    assert sh(f'order_field "{f}" resumed', tmp_path) == "1"
    text = f.read_text(encoding="utf-8")
    assert "plain order" in text and ".patch" not in text


def test_daily_limit_holds_automatic_orders_only(tmp_path):
    _file(tmp_path)
    order(tmp_path, "0009_user.md", "title: from the user\nmodel: opus")
    pick = f'FIX_AUTO_ORDERS_PER_DAY=5; STATE_DIR="{tmp_path}/state"; basename "$(pick_order)"'   # own limit: the default may change
    assert sh(pick, tmp_path) == "0001_auto_blocked.md"
    sh(f'for j in a b c d; do auto_order_mark "{tmp_path}/state" $j; done', tmp_path)
    assert sh(f'auto_order_count "{tmp_path}/state"', tmp_path) == "4"
    assert sh(pick, tmp_path) == "0001_auto_blocked.md"                       # the 5th may still run
    sh(f'auto_order_mark "{tmp_path}/state" e', tmp_path)
    assert sh(f'auto_order_count "{tmp_path}/state"', tmp_path) == "5"
    assert sh(pick, tmp_path) == "0009_user.md"                               # the 6th waits until tomorrow


@pytest.mark.parametrize("line,waits", [("FIX_RESULT: blocked 범위 밖 · 판단 #12", True), ("FIX_RESULT: blocked x · 만든 판단 id 31", True),
                                        ("FIX_RESULT: blocked 원인 미확정 · 만든 판단 없음", False), ("FIX_RESULT: blocked 필링 20180514004531 · 판단 id 없음", False)])
def test_a_job_that_waits_for_the_user_is_not_escalated(line, waits, tmp_path):
    assert sh(f'waits_for_user "{line}" && echo yes || echo no', tmp_path) == ("yes" if waits else "no")


@pytest.mark.parametrize("outcome,rc,line,has,lacks", [
    ("fail", 124, "FIX_RESULT 없음 · 커밋 안 된 수정: /x/a.patch", ["시간 초과(120분)", "패치로 보관"], ["못 푼 일"]),
    ("fail", 124, "", ["시간 초과(120분)"], ["못 푼 일", "패치"]),
    ("fail", 1, "", ["결과 없이", "rc=1"], ["못 푼 일", "시간 초과"]),
    ("test_fail", 0, "FIX_RESULT: test_fail x", ["테스트 실패"], ["못 푼 일", "시간 초과"]),
    ("blocked", 0, "FIX_RESULT: blocked x", ["opus 재시도로도 못 푼 일"], ["시간 초과"]),
])
def test_order_message_tells_a_time_limit_from_a_failure(tmp_path, outcome, rc, line, has, lacks):
    msg = sh(f'order_message opus 0033_auto_defect {outcome} {rc} "{line}" 7200', tmp_path)
    assert "0033_auto_defect" in msg and len(msg) < 200 and "\n" not in msg
    assert all(h in msg for h in has) and not any(x in msg for x in lacks)


@pytest.mark.parametrize("line,log,want", [
    ("FIX_RESULT: ok 배치 1", "{}", "ok"),
    ("FIX_RESULT: reload_requested 598 13667", "{}", "ok"),
    ("FIX_RESULT: test_fail x", "{}", "test_fail"),
    ("FIX_RESULT: usage_stop 5시간 95%", "{}", "usage_limit"),
    ("FIX_RESULT: blocked 5시간 사용량 95%(상한 93%)로 코드 수정·배치 생성 전에 중단(배치·판단 없음)", "{}", "usage_limit"),   # 2026-12-31
    ("FIX_RESULT: blocked 원인 미확정 · 만든 판단 없음", "{}", "blocked"),
    ("FIX_RESULT: blocked mn32 원인 미확정, 판정 대기, 필링 20180514004531. 조사를 더 하지 않은 까닭은 원문 부족이고 사용량 95% 와는 무관", "{}", "blocked"),
    ("FIX_RESULT: blocked 사용량 상한 변경 필요 · 판단 #12", "{}", "blocked"),       # waits for the user's answer
    ("", '{"is_error": true, "result": "Claude AI usage limit reached|1798700000"}', "usage_limit"),
    ("", '{"is_error": false, "result": "the usage limit reached text of a normal answer"}', "fail"),
    ("", "", "fail"),                                                                    # killed by the time limit
])
def test_job_outcome_tells_a_usage_stop_from_a_blocked_job(tmp_path, line, log, want):
    f = tmp_path / "log.json"
    f.write_text(log, encoding="utf-8")
    for lc in ("C", "ko_KR.UTF-8"):
        assert sh(f'job_outcome "{line}" "{f}"', tmp_path, {"LC_ALL": lc}) == want


def test_a_usage_stop_returns_the_order_and_blocks_nothing(tmp_path):
    src = (ROOT / "scripts/fix_runner.sh").read_text(encoding="utf-8")
    start = src.index('    if [ -n "$order_file" ]; then\n      case "$outcome" in')
    block = src[start:src.index('    if [ "$outcome" = ok ]; then\n      fail_count', start)]
    st = tmp_path / "state"
    st.mkdir()
    run = tmp_path / "orders" / "running"
    run.mkdir(parents=True)
    (run / "0099_x.md").write_text("---\ntitle: x\n---\n", encoding="utf-8")
    out = sh('notify() { echo "SENT $1"; }; fix_log() { echo "LOG $1"; }; sleep() { echo "SLEEP $1"; }; '
             f'STATE_DIR="{st}"; IDLE_WAIT=1800; JOB_KIND=order; JOB_KEY=order:x; JOB_NOTE=0099_x; auto=1; auto_src=""; '
             f'order_file="{run}/0099_x.md"; outcome=usage_limit; rc=0; line="FIX_RESULT: usage_stop 95%"; MODEL=opus; MODEL_HARD=opus; '
             f'FOLLOWUP_FILE=/none; logf=/none\nfor once in 1; do\n{block}\ndone', tmp_path)
    assert "SENT" not in out and "SLEEP 1800" in out
    assert not (st / "blocked_jobs.tsv").exists() and not (st / "consecutive_blocked").exists()
    assert "사용량 때문에 중단" in (tmp_path / "orders/pending/0099_x.md").read_text(encoding="utf-8")


@pytest.mark.parametrize("order,auto,outcome,sent", [
    ("o.md", "", "fail", "시간 초과(120분)"),        # hand-written order cut off
    ("o.md", "1", "fail", "시간 초과(120분)"),       # automatic order: one notice, not two
    ("", "", "fail", ""),                            # a queue job is not an order
    ("o.md", "", "test_fail", ""),                   # goes back to pending, not to blocked
    ("o.md", "", "ok", ""),
])
def test_runner_notifies_for_a_hand_written_order_that_did_not_finish(tmp_path, order, auto, outcome, sent):
    _notify_block(tmp_path, order, auto, outcome, sent, resume="")


@pytest.mark.parametrize("auto", ["", "1"])
def test_runner_says_nothing_when_a_timed_out_order_goes_back(tmp_path, auto):
    _notify_block(tmp_path, "o.md", auto, "fail", "", resume="1")


def _notify_block(tmp_path, order, auto, outcome, sent, resume):
    src = (ROOT / "scripts/fix_runner.sh").read_text(encoding="utf-8")
    start = src.index('    if [ "$outcome" = usage_limit ]; then        # the job comes back')
    block = src[start:src.index('    [ -n "$new_order" ] && fix_log', start)]
    out = sh('notify() { echo "SENT $1"; }; file_followup() { return 1; }; '
             f'resume_order="{resume}"; order_file="{order}"; auto="{auto}"; auto_src=""; outcome={outcome}; rc=124; line=""; job_timeout=""; RUN_TIMEOUT=7200; '
             f'MODEL=opus; MODEL_HARD=opus; JOB_NOTE=0099_manual; job_id=x; FOLLOWUP_FILE=/none; logf=/none\n{block}', tmp_path)
    assert out.count("SENT") == (1 if sent else 0) and sent in out


def test_unblock_removes_only_that_job(tmp_path):
    st = tmp_path / "state"
    sh(f'block_job "{st}" new:note:extra_row a; block_job "{st}" finish:7 b; unblock_job "{st}" new:note:extra_row', tmp_path)
    assert sh(f'job_blocked "{st}" new:note:extra_row && echo yes || echo no', tmp_path) == "no"
    assert sh(f'job_blocked "{st}" finish:7 && echo yes || echo no', tmp_path) == "yes"


def test_unfinished_edits_are_set_aside_and_the_tree_is_clean(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    go = lambda cmd: sh(f'cd "{repo}"; {cmd}', tmp_path)
    go("git init -q .; git config user.email a@b; git config user.name t; echo one > a.txt; git add a.txt; git commit -qm x; echo mine > keep.txt")
    go(f'untracked_files > "{tmp_path}/before"')
    assert go(f'set_aside_edits "{tmp_path}/u" "{tmp_path}/before"').endswith("rc=1")          # nothing to save
    go("echo two > a.txt; echo new > b.txt")
    patch = go(f'set_aside_edits "{tmp_path}/u" "{tmp_path}/before"')
    assert (repo / "a.txt").read_text() == "one\n" and not (repo / "b.txt").exists()
    assert (repo / "keep.txt").read_text() == "mine\n"                                         # was there before: not touched
    assert go("tree_dirty && echo dirty || echo clean") == "clean"
    go(f'git apply "{patch}"')
    assert (repo / "a.txt").read_text() == "two\n" and (repo / "b.txt").read_text() == "new\n"


# ---- code sync --------------------------------------------------------------------------------------------------------

def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args], cwd=cwd,
                          check=True, capture_output=True, text=True).stdout.strip()


def _commit(repo: Path, name: str, text: str) -> None:
    (repo / name).write_text(text, encoding="utf-8")
    _git(repo, "add", name)
    _git(repo, "commit", "-qm", name)


def _diverged(tmp_path: Path, local_file: str, remote_file: str) -> tuple[Path, Path]:
    """A worktree with one unpushed commit while origin/main has moved on."""
    origin, work, other = tmp_path / "origin.git", tmp_path / "work", tmp_path / "other"
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(origin))
    _git(tmp_path, "clone", "-q", str(origin), str(work))
    _commit(work, "base.txt", "base\n")
    _git(work, "push", "-q", "origin", "HEAD:main")
    _git(tmp_path, "clone", "-q", str(origin), str(other))
    _commit(other, remote_file, "remote\n")
    _git(other, "push", "-q", "origin", "HEAD:main")
    _commit(work, local_file, "local\n")
    _git(work, "fetch", "-q", "origin")
    return work, origin


def _publish(work: Path, test_cmd: str) -> int:
    env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com"}
    return subprocess.run(["bash", "-c", f'. "{LIB}"\npublish_diverged {test_cmd}'], cwd=work, env=env,
                          capture_output=True, text=True).returncode


def test_publish_diverged_merges_and_pushes(tmp_path):
    work, origin = _diverged(tmp_path, "local.txt", "remote.txt")
    assert _publish(work, "true") == 0
    assert _git(origin, "rev-parse", "main") == _git(work, "rev-parse", "HEAD")
    assert (work / "local.txt").exists() and (work / "remote.txt").exists()


@pytest.mark.parametrize("remote_file, test_cmd", [("remote.txt", "false"), ("same.txt", "true")])
def test_publish_diverged_restores_head_on_failing_test_or_conflict(tmp_path, remote_file, test_cmd):
    work, origin = _diverged(tmp_path, "same.txt", remote_file)
    head, pushed = _git(work, "rev-parse", "HEAD"), _git(origin, "rev-parse", "main")
    assert _publish(work, test_cmd) == 1
    assert _git(work, "rev-parse", "HEAD") == head
    assert _git(origin, "rev-parse", "main") == pushed
    assert _git(work, "status", "--porcelain") == ""


# ---- batches left open by a cut-off job --------------------------------------------------------------------------------

def _queue(*batches):
    return json.dumps({"batches": [{"batch_id": i, "status": s, "created_at": c} for i, s, c in batches]})


def test_record_orphans_takes_only_the_jobs_own_open_batches(tmp_path):
    q = _queue((10, "open", "2026-12-30 09:00:00.1+09:00"),        # older: an interactive session's
               (11, "open", "2026-12-30 12:33:00.1+09:00"),        # created by the job
               (12, "reloading", "2026-12-30 12:40:00.1+09:00"),
               (13, "open", "2026-12-29 10:00:00.1+09:00"))        # the job's own argument
    state = tmp_path / "state"
    out = sh(f"record_orphans '{state}' '2026-12-30 12:32:39' 13 '{q}' /x/log.json", tmp_path)
    assert out.split() == ["11", "13"]
    assert sh(f"orphan_log '{state}' 11", tmp_path) == "/x/log.json"


def test_orphan_batch_id_skips_closed_batches_and_drop_removes_it(tmp_path):
    state = tmp_path / "state"
    state.mkdir()
    (state / "orphan_batches.tsv").write_text("11\t/x/a.json\n13\t/x/b.json\n", encoding="utf-8")
    q = _queue((11, "reloading", ""), (13, "open", ""))
    assert sh(f"orphan_batch_id '{state}' '{q}'", tmp_path) == "13"
    sh(f"drop_orphan '{state}' 13", tmp_path)
    assert sh(f"orphan_batch_id '{state}' '{q}'", tmp_path).endswith("rc=1")


# ---- order of the runner's jobs ---------------------------------------------------------------------------------------

def pick_job(tmp_path, batches):
    """The runner's own pick_job with a fixture queue (main is cut off: nothing runs)."""
    src = (ROOT / "scripts" / "fix_runner.sh").read_text(encoding="utf-8")
    src = src.replace('\nmain "$@"\nexit $?\n', "\n").replace('ROOT="$(cd "$(dirname "$0")/.." && pwd)"', f'ROOT="{ROOT}"')
    f = tmp_path / "runner_nomain.sh"
    f.write_text(src, encoding="utf-8")
    q = json.dumps({"batches": batches, "groups": [], "decisions": []})
    return sh(f""". "{f}"; set +u; STATE_DIR="{tmp_path / 'state'}"; queue_json() {{ echo '{q}'; }}; reload_argvs() {{ :; }}
pick_job; echo "$JOB_KIND ${{JOB_ARG##*/}}" """, tmp_path)


def test_finished_reload_comes_before_an_order(tmp_path):
    order(tmp_path, "0001_a.md", "title: x")
    batch = {"batch_id": 549, "status": "reloading", "n_to_reload": 0, "n_fixing": 17, "n_failed": 0}
    assert pick_job(tmp_path, [batch]) == "finish 549"
    assert pick_job(tmp_path, []) == "order 0001_a.md"


def test_recovery_order_comes_before_a_finished_reload(tmp_path):
    order(tmp_path, "0001_a.md", "title: x")
    order(tmp_path, "0002_b.md", "title: daily\nnight_exempt: true")
    batch = {"batch_id": 549, "status": "reloading", "n_to_reload": 0, "n_fixing": 17, "n_failed": 0}
    assert pick_job(tmp_path, [batch]) == "order 0002_b.md"
