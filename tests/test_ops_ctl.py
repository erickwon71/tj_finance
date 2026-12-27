"""scripts/ops_ctl.sh: the command Claude Duet reaches through the operations session. tmux and pgrep are stubs."""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

CTL = Path(__file__).resolve().parents[1] / "scripts" / "ops_ctl.sh"


@pytest.fixture
def box(tmp_path):
    for wt, script in (("camp_err_review", "fix_runner.sh"), ("camp_reload", "reload_worker.sh"), ("camp_run", "verify_runner.sh"),
                       ("camp_run", "machine_daemon.sh")):
        d = tmp_path / ".claude" / "worktrees" / wt / "scripts"
        d.mkdir(parents=True, exist_ok=True)
        (d / script).write_text("#!/bin/bash\n")
        (d / script).chmod(0o755)
    b = tmp_path / "bin"
    b.mkdir()
    (tmp_path / "stop").mkdir()
    (b / "tmux").write_text(f'#!/bin/bash\necho "$@" >> {tmp_path}/tmux.log\ncase "$1" in has-session) [ -e {tmp_path}/has ];;'
                            f' list-panes) cat {tmp_path}/has;; esac\n')
    (b / "pgrep").write_text(f'#!/bin/bash\n[ -e {tmp_path}/alive ]\n')
    for f in b.iterdir():
        f.chmod(0o755)

    def run(*args):
        env = {**os.environ, "PATH": f"{b}:{os.environ['PATH']}", "TJ_MAIN_REPO": str(tmp_path), "OPS_STOP_DIR": str(tmp_path / "stop"),
               "FIX_ORDERS_DIR": str(tmp_path / "orders"), "OPS_START_WAIT": "0",
               "OPS_STATE_CMD": """echo '{"work":{},"stale_batches":[]}'"""}     # health must not reach the DB here
        r = subprocess.run(["bash", str(CTL), *args], capture_output=True, text=True, env=env)
        return r.returncode, r.stdout
    run.dir = tmp_path
    run.tmux = lambda: (tmp_path / "tmux.log").read_text() if (tmp_path / "tmux.log").exists() else ""
    return run


def test_start_removes_only_its_own_stop_file(box):
    for f in ("STOP_FIX", "STOP_VERIFY"):
        (box.dir / "stop" / f).touch()
    rc, out = box("start", "fix")
    assert rc == 0 and "STOP_FIX 삭제" in out
    assert not (box.dir / "stop" / "STOP_FIX").exists() and (box.dir / "stop" / "STOP_VERIFY").exists()
    assert "new-session -d -s fix_runner" in box.tmux()


def test_start_twice_does_not_launch_a_second_runner(box):
    (box.dir / "alive").touch()
    assert "이미 실행 중" in box("start", "reload")[1]
    assert "new-session" not in box.tmux() and "respawn" not in box.tmux()


def test_start_reuses_an_idle_window_and_leaves_a_busy_one(box):
    (box.dir / "has").write_text("zsh\n")
    assert box("start", "fix")[0] == 0 and "respawn-pane" in box.tmux()
    (box.dir / "tmux.log").unlink()
    (box.dir / "has").write_text("claude\n")
    rc, out = box("start", "fix")
    assert rc == 2 and "손대지 않음" in out and "respawn" not in box.tmux()


def test_stop_is_graceful(box):
    (box.dir / "alive").touch()
    assert "정지 예약" in box("stop", "verify")[1]
    assert (box.dir / "stop" / "STOP_VERIFY").exists() and box.tmux() == ""


def test_order_is_filed_for_the_fix_runner(box):
    rc, out = box("order", "제목\nmodel: fable", "본문은 스무 글자가 넘어야 등록된다고 정했다", "opus")
    text = (box.dir / "orders" / "pending" / "0001_ops.md").read_text()
    assert rc == 0 and text.startswith("---\ntitle: 제목 model: fable\nmodel: opus\norigin: ops\n---")
    assert box("order", "제목", "짧다")[0] == 2 and box("order", "제목", "본문은 스무 글자가 넘어야 등록된다고 정했다", "fable")[0] == 2


def test_bad_input_is_refused(box):
    assert box("start", "all")[0] == 2 and box("orders", "../../etc/passwd")[0] == 2 and box("log", "fix", "5; ls")[0] == 2
    assert box("rm")[0] == 2 and box.tmux() == ""


def test_health_names_a_runner_that_died(box):
    out = box("health")[1]
    assert "fix 러너가 정지 파일 없이 꺼져 있다" in out
    for f in ("STOP_FIX", "STOP_RELOAD", "STOP_MACHINE"):
        (box.dir / "stop" / f).touch()
    assert "러너가 정지 파일 없이" not in box("health")[1]


def test_it_never_kills_types_or_answers():
    src = "\n".join(ln for ln in CTL.read_text().splitlines() if not ln.lstrip().startswith("#"))
    for word in ("send-keys", "kill-session", "kill-server", "pkill", "psql", "vq.py", "telegram.sh"):
        assert word not in src
