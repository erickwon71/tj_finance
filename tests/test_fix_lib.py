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

@pytest.mark.parametrize("hour,night", [("21", False), ("22", True), ("23", True), ("00", True), ("07", True), ("08", False), ("09", False), ("12", False)])
def test_is_night(hour, night, tmp_path):
    out = sh(f"is_night {hour} && echo night || echo day", tmp_path)
    assert out == ("night" if night else "day")


def test_night_batch_marks_once(tmp_path):
    d = tmp_path / "state"
    assert sh(f'night_batch_allowed "{d}" && echo yes || echo no', tmp_path) == "yes"
    sh(f'night_batch_mark "{d}"', tmp_path)
    assert sh(f'night_batch_allowed "{d}" && echo yes || echo no', tmp_path) == "no"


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
    for needle in ["git push --force", "git push -f", "psql", "dropdb", "rm -rf", "telegram.sh", "raw_report"]:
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
    # a harmless process whose command line matches the guard pattern
    p = subprocess.Popen(["bash", "-c", "exec -a 'vq.py batch reload 9999' sleep 5"])
    try:
        for _ in range(20):
            if sh("reload_running && echo yes || echo no", tmp_path) == "yes":
                break
            subprocess.run(["sleep", "0.1"])
        assert sh("reload_running && echo yes || echo no", tmp_path) == "yes"
    finally:
        p.kill()
        p.wait()


def test_runner_opens_the_scratch_folder_only():
    """A write to SCRATCH needs --add-dir AND an Edit rule (probe 2026-12-26); scripts run as `python -I`."""
    src = (Path(__file__).resolve().parents[1] / "scripts" / "fix_runner.sh").read_text()
    assert '--add-dir "$SCRATCH"' in src and '"Edit(/$SCRATCH/**)"' in src and '"Bash($PY -I:*)"' in src
    assert "/fix_runner}" in next(ln for ln in src.splitlines() if ln.startswith("SCRATCH="))
