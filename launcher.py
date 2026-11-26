"""Local application lifecycle. Only the child started here is stopped."""
from __future__ import annotations
import argparse
import json
import os
from pathlib import Path
import socket
import signal
import subprocess
import sys
import time
import urllib.request
import webbrowser

APP_DIR = Path(__file__).resolve().parent


def free_port():
    with socket.socket() as sock:
        try:
            sock.bind(("127.0.0.1", 8501))
        except OSError:
            sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def healthy(port):
    try:
        # Loopback health checks must not go through an environment HTTP proxy.
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(f"http://127.0.0.1:{port}/_stcore/health", timeout=1) as response:
            return response.status == 200 and response.read() == b"ok"
    except (OSError, ValueError):
        return False


def lock_file(handle):
    handle.seek(0)
    if os.name == "nt":
        import msvcrt
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)


def main():
    if os.name == "nt":
        signal.signal(signal.SIGBREAK, signal.default_int_handler)
    parser = argparse.ArgumentParser()
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--smoke-test", action="store_true", help="Render the dashboard, start the server, then stop.")
    args = parser.parse_args()
    run_dir = APP_DIR / ".run"
    run_dir.mkdir(exist_ok=True)
    state_path = run_dir / "server.json"
    handle = (run_dir / "launcher.lock").open("a+b")
    handle.write(b"0")
    handle.flush()
    try:
        lock_file(handle)
    except OSError:
        # Another launch owns the package lock; allow its startup to finish.
        for _ in range(300):
            try:
                port = int(json.loads(state_path.read_text())["port"])
                if 1024 <= port <= 65535 and healthy(port):
                    url = f"http://127.0.0.1:{port}/"
                    print("Sportsbook Lab is already running: " + url, flush=True)
                    if not (args.no_browser or args.smoke_test):
                        webbrowser.open(url)
                    return 0
            except (OSError, ValueError, KeyError):
                pass
            time.sleep(.5)
        print("Another launch is still starting. See .run/server.log.", flush=True)
        return 1
    process = None
    log_path = run_dir / "server.log"
    try:
        port = free_port()
        state_path.write_text(json.dumps({"port": port}), encoding="utf-8")
        check_command = [sys.executable, "-u", str(APP_DIR / "run_server.py")]
        command = [sys.executable, "-m", "streamlit", "run", str(APP_DIR / "app.py"),
                   "--server.address=127.0.0.1", f"--server.port={port}", "--server.headless=true",
                   "--browser.gatherUsageStats=false", "--server.fileWatcherType=none",
                   "--client.toolbarMode=minimal"]
        environment = os.environ.copy()
        environment.pop("PYTHONHOME", None)
        environment.pop("PYTHONPATH", None)
        print("Starting Sportsbook Product Analytics Lab...", flush=True)
        print("Preparing and checking the dashboard. The first start may take about a minute.", flush=True)
        print("The browser will open automatically when the dashboard is ready.", flush=True)
        with log_path.open("w", encoding="utf-8") as log:
            # AppTest runs in a separate process: its mocked Streamlit runtime
            # and configuration callbacks must not leak into the real server.
            process = subprocess.Popen(check_command, cwd=APP_DIR, env=environment, stdout=log,
                                       stderr=subprocess.STDOUT)
            deadline = time.monotonic() + 150
            while process.poll() is None:
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    if time.monotonic() >= deadline:
                        raise RuntimeError("The dashboard check timed out. Details: " + str(log_path))
                    print("Still preparing the dashboard. Please keep this window open...", flush=True)
            if process.returncode != 0:
                raise RuntimeError("The app did not become ready. Details: " + str(log_path))
            print("Dashboard check passed. Starting the local server...", flush=True)
            process = subprocess.Popen(command, cwd=APP_DIR, env=environment, stdout=log,
                                       stderr=subprocess.STDOUT)
            deadline = time.monotonic() + 60
            next_progress = time.monotonic() + 10
            while time.monotonic() < deadline and process.poll() is None:
                if healthy(port):
                    break
                if time.monotonic() >= next_progress:
                    print("Still preparing the dashboard. Please keep this window open...", flush=True)
                    next_progress += 10
                time.sleep(.25)
            else:
                raise RuntimeError("The app did not become ready. Details: " + str(log_path))
            url = f"http://127.0.0.1:{port}/"
            print("Ready: " + url, flush=True)
            if args.smoke_test:
                print("SMOKE TEST PASSED", flush=True)
                return 0
            if not args.no_browser:
                webbrowser.open(url)
            print("Keep this window open while using the app. Press Ctrl+C to stop.", flush=True)
            return process.wait()
    except KeyboardInterrupt:
        print("\nStopping Sportsbook Lab...", flush=True)
        return 0
    except Exception as error:
        print(str(error), file=sys.stderr, flush=True)
        return 1
    finally:
        if process is not None and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
        state_path.unlink(missing_ok=True)
        handle.close()


if __name__ == "__main__":
    raise SystemExit(main())
