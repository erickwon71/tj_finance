"""Continuity of the unattended operation: stop records, restart limit, verify switch, health, reload detection, 8am report.

Simulations only (also run by `scripts/ops_ctl.sh selftest`): temp directories, stubbed processes and state, no database and
no Telegram (NOTIFY is a stub that writes to a file).
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
FIX_LIB = ROOT / "scripts" / "fix_lib.sh"
OPS_LIB = ROOT / "scripts" / "ops_lib.sh"
CTL = ROOT / "scripts" / "ops_ctl.sh"


@pytest.fixture
def ops(tmp_path):
    """ops_lib.sh in a bash subprocess: temp stop/state dirs, stub ops_ctl, pgrep and notify."""
    (tmp_path / "bin").mkdir()
    (tmp_path / "stop").mkdir()
    stubs = {"ctl": f'#!/bin/bash\necho "$@" >> {tmp_path}/ctl.log\n',
             "notify": f'#!/bin/bash\necho "$1" >> {tmp_path}/notify.log\n',
             "bin/pgrep": f'#!/bin/bash\n[ -e {tmp_path}/alive ]\n'}
    for name, body in stubs.items():
        (tmp_path / name).write_text(body)
        (tmp_path / name).chmod(0o755)

    def run(snippet, state=None):
        env = {**os.environ, "PATH": f"{tmp_path}/bin:{os.environ['PATH']}", "OPS_STOP_DIR": str(tmp_path / "stop"),
               "OPS_STATE_DIR": str(tmp_path / "state"), "OPS_CTL": str(tmp_path / "ctl"), "NOTIFY": str(tmp_path / "notify"),
               "FIX_ORDERS_DIR": str(tmp_path / "orders")}
        if state is not None:
            env["OPS_STATE_CMD"] = f"echo '{json.dumps(state)}'"
        r = subprocess.run(["bash", "-c", f'. "{OPS_LIB}"\n{snippet}'], capture_output=True, text=True, env=env)
        return r.stdout.strip()

    read = lambda name: (tmp_path / name).read_text() if (tmp_path / name).exists() else ""
    run.dir = tmp_path
    run.ctl = lambda: read("ctl.log")
    run.sent = lambda: read("notify.log")
    return run


# ---- 1. stop records and restart ---------------------------------------------------------------------------------------

@pytest.mark.parametrize("content,kind", [("", "user"), ("user 2026-12-27", "user"), ("auto: chrome_down run 1", "auto")])
def test_stop_file_tells_who_stopped(ops, content, kind):
    (ops.dir / "stop" / "STOP_VERIFY").write_text(content)
    assert ops("ops_stopfile_kind verify") == kind


@pytest.mark.parametrize("rc,kind,marker", [(0, "end", False), (130, "user", False), (5, "auto", False), (137, "crash", True)])
def test_runner_exit_is_classified(ops, rc, kind, marker):
    ops(f"ops_runner_begin fix; ops_runner_exit fix {rc}")
    assert (ops.dir / "state" / "run_fix").exists() is marker
    assert f" {kind} " in (ops.dir / "state" / "last_stop_fix").read_text()


def test_the_exit_trap_records_a_safety_stop(ops):
    ops('bash -c \'. "%s"; ops_runner_begin reload; trap "ops_runner_exit reload \\$?" EXIT; exit 3\'' % OPS_LIB)
    assert ops("ops_down_kind reload") == "auto" and not (ops.dir / "state" / "run_reload").exists()


def test_only_a_crashed_runner_is_restarted(ops):
    ops("ops_runner_begin fix; ops_runner_begin reload; ops_runner_exit reload 4")
    (ops.dir / "stop" / "STOP_MACHINE").touch()
    ops("ops_runner_begin machine; ops_supervise")
    assert ops.ctl().split("\n")[:-1] == ["start fix"]      # not the safety stop, not the user stop, not the never-started one


def test_restart_stops_after_three_an_hour_and_reports_once(ops):
    ops("ops_runner_begin fix")
    ops("ops_supervise; ops_supervise; ops_supervise; ops_supervise; ops_supervise")
    assert ops.ctl().count("start fix") == 3
    assert ops.sent().count("재기동을 멈춤") == 1


def test_a_running_runner_is_left_alone(ops):
    (ops.dir / "alive").touch()
    ops("ops_runner_begin fix; ops_supervise")
    assert ops.ctl() == ""


def test_a_runner_sees_itself_as_alive(tmp_path):
    # macOS pgrep leaves its own ancestors out unless -a is given: a runner calling ops_supervise looked dead to itself.
    (tmp_path / "scripts").mkdir()
    script = tmp_path / "scripts" / "selfprobe_runner_0006.sh"
    script.write_text(f'. "{OPS_LIB}"\nFIX_RUNNER_PROC_PATTERN="^(/bin/)?bash (.*/)?scripts/selfprobe_runner_0006"\n'
                      'ops_alive fix && echo alive || echo dead\n')
    r = subprocess.run(["bash", str(script)], capture_output=True, text=True, env={**os.environ, "OPS_STOP_DIR": str(tmp_path)})
    assert r.stdout.strip() == "alive"


# ---- 2/3. note completion and the one-time verify switch ---------------------------------------------------------------

def _queue(groups=(), held=(), batches=(), pending_withdraw=0):
    return {"groups": [{"n_issues": n} for n in groups], "held": [{"n": n} for n in held],
            "batches": [{"status": s} for s in batches], "pending_withdraw": pending_withdraw}


def test_note_completion_counts_held_apart():
    from fin2.verification.ops_report import note_completion
    c = note_completion(_queue(groups=[1430, 1112, 944, 59], held=[687, 4, 2]), 0, 4238)
    assert (c["waiting"], c["held"], c["other"], c["done"]) == (3545, 693, 0, False)
    assert note_completion(_queue(held=[693]), 0, 693)["done"] is True
    assert note_completion(_queue(), 1, 0)["done"] is False
    assert note_completion(_queue(batches=["reloading"]), 0, 0)["done"] is False
    assert note_completion(_queue(batches=["waiting_decision"]), 0, 0)["done"] is True


DONE, NOT_DONE = {"note": {"done": True}}, {"note": {"done": False}}


def test_verify_is_switched_on_once_and_releases_the_old_stop_file(ops):
    stop = ops.dir / "stop" / "STOP_VERIFY"
    stop.touch()
    ops("ops_maybe_start_verify", state=NOT_DONE)
    assert stop.exists() and ops.ctl() == ""
    ops("ops_maybe_start_verify", state=DONE)
    assert not stop.exists() and ops.ctl() == "start verify\n" and "verify 러너를 켬" in ops.sent()
    stop.touch()                                            # a later user stop stays
    ops("ops_maybe_start_verify", state=DONE)
    assert stop.exists() and ops.ctl() == "start verify\n"


def test_verify_stays_off_when_the_user_stopped_it_again(ops):
    stop = ops.dir / "stop" / "STOP_VERIFY"
    stop.touch()
    os.utime(stop, (1_000_000, 1_000_000))
    ops("ops_maybe_start_verify", state=NOT_DONE)
    stop.touch()
    ops("ops_maybe_start_verify", state=DONE)
    assert stop.exists() and ops.ctl() == "" and "켜지 않음" in ops.sent()


# ---- 4. health ---------------------------------------------------------------------------------------------------------

def _health(tmp_path, state, alive=False, stops=()):
    (tmp_path / "bin").mkdir(exist_ok=True)
    (tmp_path / "stop").mkdir(exist_ok=True)
    (tmp_path / "bin" / "pgrep").write_text(f"#!/bin/bash\nexit {0 if alive else 1}\n")
    (tmp_path / "bin" / "pgrep").chmod(0o755)
    for name, content in stops:
        (tmp_path / "stop" / name).write_text(content)
    env = {**os.environ, "PATH": f"{tmp_path}/bin:{os.environ['PATH']}", "TJ_MAIN_REPO": str(tmp_path),
           "OPS_STOP_DIR": str(tmp_path / "stop"), "OPS_STATE_DIR": str(tmp_path / "state"),
           "FIX_ORDERS_DIR": str(tmp_path / "orders"), "OPS_STATE_CMD": f"echo '{json.dumps(state)}'"}
    return subprocess.run(["bash", str(CTL), "health"], capture_output=True, text=True, env=env).stdout


STATE = {"work": {"fix": 5, "reload": 0, "verify": 6, "machine": 0},
         "stale_batches": [{"batch_id": 502, "scope": "note", "status": "reloading", "since": "12-27 10:00"}]}


def test_health_marks_down_with_work_and_stale_batches(tmp_path):
    out = _health(tmp_path, STATE, stops=[("STOP_VERIFY", "")])
    assert "fix 러너가 일이 남은 채 꺼져 있다(남은 5건" in out
    assert "verify 러너가 일이 남은 채 꺼져 있다(남은 6건, 정지 종류 user)" in out
    assert "reload 러너가 일이 남은 채" not in out
    assert "배치 502[note] reloading 상태로 2시간 넘게" in out


def test_health_marks_a_scheduled_stop(tmp_path):
    out = _health(tmp_path, {"work": {}, "stale_batches": []}, alive=True, stops=[("STOP_FIX", "user x")])
    assert "문제: fix 러너 정지 예약(user 정지)" in out


# ---- 7. 08:00 report ---------------------------------------------------------------------------------------------------

def test_fix_runs_of_the_last_day(tmp_path):
    from fin2.verification.ops_report import fix_runs_24h
    tsv = tmp_path / "runs.tsv"
    tsv.write_text("2026-12-25 09:00:00\tnew\ta\t0\tFIX_RESULT: ok old\n"
                   "2026-12-27 07:00:00\tnew\ta\t0\tFIX_RESULT: ok b\n"
                   "2026-12-27 07:30:00\tfinish\ta\t1\tnone\n", encoding="utf-8")
    assert fix_runs_24h(tsv, datetime(2026, 12, 27, 8)) == {"ok": 1, "no_result": 1}


def test_report_text_has_every_part():
    from fin2.verification.ops_report import format_report
    st = {"counts": {"report": {}, "biz": {}, "note": {"open": 10}}, "held": {"report": 0, "biz": 0, "note": 3},
          "note": {"waiting": 7, "fixing": 0, "reloading": 0, "done": False}}
    act = {"new": 2, "events": {"fixed": 4}, "reloaded": {"done": 9}, "verify_runs": {}, "decisions": [12]}
    out = format_report(st, act, {"ok": 1}, {"note": 15}, "문제: 없음", "통과 3 passed")
    for part in ("ok 1", "fixed 4", "완료 9", "note 10 (-5), 보류 3", "대기 판단: #12", "문제: 없음", "selftest: 통과"):
        assert part in out, part


def test_report_is_sent_once_in_the_morning_only(tmp_path):
    from fin2.verification.ops_report import send_morning
    (tmp_path / "telegram.sh").write_text(f'#!/bin/bash\necho sent >> {tmp_path}/sent\n')
    (tmp_path / "telegram.sh").chmod(0o755)
    build = lambda previous: ("body", {"note": 1})
    go = lambda h: send_morning(datetime(2026, 12, 28, h), tmp_path, build)
    assert go(7) == "보고 시간 아님" and go(8) == "보냄" and go(9) == "오늘 이미 보냄"
    assert (tmp_path / "sent").read_text() == "sent\n"


# ---- duplicate reload detection ----------------------------------------------------------------------------------------

def test_reload_running_sees_a_real_python_reload(tmp_path):
    # A real interpreter, not a renamed `sleep`: the macOS framework build shows itself as ".../MacOS/Python".
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts" / "vq.py").write_text("import sys, time\nprint('up', flush=True)\ntime.sleep(20)\n")
    p = subprocess.Popen([sys.executable, "scripts/vq.py", "batch", "reload", "999999"], cwd=tmp_path, stdout=subprocess.PIPE)
    try:
        assert p.stdout.readline().strip() == b"up"
        r = subprocess.run(["bash", "-c", f'. "{FIX_LIB}"; pgrep -f "$RELOAD_PROC_PATTERN" | grep -qx {p.pid}'])
        assert r.returncode == 0
    finally:
        p.kill()
        p.wait()
