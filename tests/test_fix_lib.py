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
    # a batch that left the queue (empty status) counts as finished
    stub_gone = 'batch_status() { echo ""; }\n'
    assert sh(stub_gone + "basename \"$(pick_order)\"", tmp_path) == "0001_wait.md"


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


def test_fail_count(tmp_path):
    f = tmp_path / "fails"
    assert sh(f'fail_count "{f}" fail', tmp_path) == "1"
    assert sh(f'fail_count "{f}" fail', tmp_path) == "2"
    assert sh(f'fail_count "{f}" ok', tmp_path) == "0"
    assert sh(f'fail_count "{f}" fail', tmp_path) == "1"


# ---- scripts ----------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("name", ["fix_lib.sh", "fix_runner.sh", "reload_worker.sh", "ops_status.sh"])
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
