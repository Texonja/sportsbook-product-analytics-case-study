"""Launch the real server from a relocated path and verify its lifecycle."""
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import time
import pytest
import launcher

@pytest.fixture
def package(tmp_path):
    folder = tmp_path / "Sportsbook prikaz čć sa razmacima"
    folder.mkdir()
    shutil.copy2(Path(launcher.__file__), folder / "launcher.py")
    shutil.copy2(Path(launcher.__file__).with_name("run_server.py"), folder / "run_server.py")
    (folder / "app.py").write_text("import streamlit as st\nst.title('Launch integration fixture')\n")
    return folder

def await_state(folder, process):
    deadline = time.monotonic() + 45
    while time.monotonic() < deadline and process.poll() is None:
        try:
            port = json.loads((folder / ".run/server.json").read_text())["port"]
            if launcher.healthy(port):
                return port
        except (OSError, ValueError):
            pass
        time.sleep(.1)
    raise AssertionError("Launcher did not become ready")

def stop(process):
    if process.poll() is None:
        # Ctrl+C invokes the launcher's own cleanup on Windows.
        if os.name == "nt":
            import signal
            process.send_signal(signal.CTRL_BREAK_EVENT)
        else:
            import signal
            process.send_signal(signal.SIGINT)
        try:
            process.wait(timeout=15)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
            raise

def test_double_launch_reuses_server_and_stop_closes_its_port(package):
    flags = subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
    first = subprocess.Popen([sys.executable, str(package / "launcher.py"), "--no-browser"],
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, creationflags=flags)
    try:
        port = await_state(package, first)
        second = subprocess.run([sys.executable, str(package / "launcher.py"), "--no-browser"],
                                capture_output=True, timeout=45)
        assert second.returncode == 0, second.stdout + second.stderr
        assert b"already running" in second.stdout
        assert str(port).encode() in second.stdout
        assert first.poll() is None
    finally:
        stop(first)
    assert not launcher.healthy(port)
    assert not (package / ".run/server.json").exists()

def test_busy_default_port_is_not_stopped_or_reused(package):
    with socket.socket() as blocker:
        try:
            blocker.bind(("127.0.0.1", 8501))
        except OSError:
            pass  # The user's existing app supplies the occupied port.
        else:
            blocker.listen()
        run = subprocess.run([sys.executable, str(package / "launcher.py"), "--smoke-test"],
                             capture_output=True, timeout=60)
        assert run.returncode == 0, run.stdout + run.stderr
        assert b"SMOKE TEST PASSED" in run.stdout
        assert b"Ready: http://127.0.0.1:8501/" not in run.stdout
        with socket.socket() as probe, pytest.raises(OSError):
            probe.bind(("127.0.0.1", 8501))

def test_startup_failure_is_reported_and_lock_can_be_reused(package):
    (package / "app.py").unlink()
    run = subprocess.run([sys.executable, str(package / "launcher.py"), "--smoke-test"], capture_output=True, timeout=60)
    assert run.returncode != 0
    assert b"did not become ready" in run.stderr
    assert "does not exist" in (package / ".run/server.log").read_text(encoding="utf-8")
    assert not (package / ".run/server.json").exists()
    (package / "app.py").write_text("import streamlit as st\nst.title('Recovered')\n")
    run = subprocess.run([sys.executable, str(package / "launcher.py"), "--smoke-test"], capture_output=True, timeout=60)
    assert run.returncode == 0


def test_script_exception_never_reports_ready(package):
    # A Streamlit HTTP health check alone passes even when the app crashes.
    (package / "app.py").write_text("import streamlit as st\nst.title('Broken')\nraise RuntimeError('broken dashboard fixture')\n")
    run = subprocess.run([sys.executable, str(package / "launcher.py"), "--smoke-test"],
                         capture_output=True, timeout=60)
    assert run.returncode != 0
    assert b"Ready:" not in run.stdout
    assert b"SMOKE TEST PASSED" not in run.stdout
    assert "broken dashboard fixture" in (package / ".run/server.log").read_text(encoding="utf-8")
    assert not (package / ".run/server.json").exists()
