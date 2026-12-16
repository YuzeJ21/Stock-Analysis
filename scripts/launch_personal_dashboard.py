#!/usr/bin/env python3
"""Open the personal Stock Analysis checkout in the Mac's default browser."""

from __future__ import annotations

import argparse
from contextlib import ExitStack
import errno
import fcntl
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import socket
import stat
import subprocess
import sys
import tempfile
import time


HOST = "127.0.0.1"
PORTS = range(8509, 8514)
START_TIMEOUT = 35
DISCOVER = "/?mode=research&page=discover"
LSOF = "/usr/sbin/lsof"
LAUNCH_SOURCE_FILES = (
    ".streamlit/config.toml",
    "pyproject.toml",
    "requirements.txt",
    "scripts/launch_personal_dashboard.py",
)


class LaunchError(RuntimeError):
    """A startup problem that can be shown in the launcher window."""


def _system_output(args):
    return subprocess.run(args, capture_output=True, text=True, timeout=3).stdout


def _listeners(port):
    """Return listening addresses grouped by PID from the macOS lsof fields."""
    output = _system_output([LSOF, "-nP", "-a", f"-iTCP:{port}", "-sTCP:LISTEN", "-Fpn"])
    listeners = {}
    pid = None
    for line in output.splitlines():
        if line.startswith("p") and line[1:].isdigit():
            pid = int(line[1:])
            listeners.setdefault(pid, set())
        elif line.startswith("n") and pid is not None:
            listeners[pid].add(line[1:])
    return listeners


def _healthy(port):
    connection = http.client.HTTPConnection(HOST, port, timeout=1)
    try:
        connection.request("GET", "/_stcore/health")
        response = connection.getresponse()
        return response.status == 200 and response.read(8).strip() == b"ok"
    except (OSError, http.client.HTTPException):
        return False
    finally:
        connection.close()


def _same_app(checkout, port, *, pid, log):
    expected = {pid: {f"{HOST}:{port}"}}
    if _listeners(port) != expected:
        return False
    cwd = _system_output([LSOF, "-a", "-p", str(pid), "-d", "cwd", "-Fn"])
    if f"n{checkout}" not in cwd.splitlines():
        return False
    output_file = _system_output([LSOF, "-a", "-p", str(pid), "-d", "1", "-Fn"])
    if f"n{log}" not in output_file.splitlines() or not _healthy(port):
        return False
    return _listeners(port) == expected


def _listener_record(runtime, foreground):
    return runtime / ("foreground-listener.json" if foreground else "listener.json")


def _source_fingerprint(checkout):
    """Identify the app source without reading research data or credentials."""
    sources = list(checkout.glob("src/**/*.py"))
    sources.extend(checkout / name for name in LAUNCH_SOURCE_FILES)
    fingerprint = hashlib.sha256()
    for path in sorted(sources):
        if path.is_symlink() or not path.is_file():
            continue
        fingerprint.update(os.fsencode(path.relative_to(checkout)))
        fingerprint.update(b"\0")
        fingerprint.update(hashlib.sha256(path.read_bytes()).digest())
    return fingerprint.hexdigest()


def _recorded_port(checkout, runtime, *, source_fingerprint, foreground=False):
    """Reuse a verified child running the current source in the requested mode."""
    try:
        record = json.loads(_listener_record(runtime, foreground).read_text())
        fields = {"port", "pid", "log", "source_fingerprint"}
        if foreground:
            fields.update({"controller_pid", "controller_log_fd"})
        if (not isinstance(record, dict) or record.keys() != fields
                or record["source_fingerprint"] != source_fingerprint):
            return None
        port, pid, log_name = (record[key] for key in ("port", "pid", "log"))
        if (type(port) is not int or port not in PORTS or type(pid) is not int or pid <= 0
                or not isinstance(log_name, str)
                or not re.fullmatch(rf"port-{port}-[a-zA-Z0-9_]+\.log", log_name)):
            return None
        if foreground:
            controller_pid, controller_fd = (record[key] for key in ("controller_pid", "controller_log_fd"))
            if (type(controller_pid) is not int or controller_pid <= 0 or controller_pid == pid
                    or type(controller_fd) is not int or controller_fd < 3):
                return None
    except (OSError, ValueError, TypeError, KeyError):
        return None
    log = runtime / log_name
    if not _same_app(checkout, port, pid=pid, log=log):
        return None
    if foreground:
        controller = _system_output([LSOF, "-a", "-p", str(controller_pid), "-d", str(controller_fd), "-Fn"])
        if f"n{log}" not in controller.splitlines():
            return None
    return port


def _free(port):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            probe.bind((HOST, port))
        except OSError as error:
            if error.errno == errno.EADDRINUSE:
                return False
            raise
    return True


def _local_environment(checkout, *, source_fingerprint):
    environment = dict(os.environ)
    environment.update(PYTHONPATH=str(checkout), STOCK_RESEARCH_ACCESS_MODE="local",
                       STOCK_RESEARCH_DATA_PROFILE="local", PYTHONDONTWRITEBYTECODE="1",
                       STOCK_RESEARCH_LAUNCH_FINGERPRINT=source_fingerprint)
    environment.pop("STOCK_RESEARCH_WORKSPACE_CONFIG", None)
    environment.pop("STOCK_RESEARCH_WORKSPACE_ID", None)
    return environment


def _check_installation(checkout, environment):
    check = subprocess.run(
        [sys.executable, "-B", "-c", "import streamlit; import src.dashboard"],
        cwd=checkout, env=environment, capture_output=True, text=True, timeout=20,
    )
    if check.returncode:
        missing = re.search(r"ModuleNotFoundError: No module named ['\"]([^'\"]+)['\"]", check.stderr)
        if missing:
            raise LaunchError(
                f"The selected Python is missing {missing.group(1)}. "
                f"Install the requirements in {checkout / 'requirements.txt'} using {sys.executable}."
            )
        detail = check.stderr.strip().splitlines()[-1:] or ["The dashboard import failed."]
        raise LaunchError(f"Could not load Stock Analysis with {sys.executable}. {detail[0]}")


def _runtime_dir(checkout):
    identity = hashlib.sha256(os.fsencode(checkout)).hexdigest()[:16]
    runtime = Path(tempfile.gettempdir()).resolve() / f"stock-analysis-{os.getuid()}-{identity}"
    runtime.mkdir(mode=0o700, exist_ok=True)
    info = runtime.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise LaunchError(f"The Stock Analysis runtime folder is not private: {runtime}")
    return runtime


def _acquire(lock):
    deadline = time.monotonic() + START_TIMEOUT
    while True:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return
        except BlockingIOError:
            if time.monotonic() >= deadline:
                raise LaunchError("Another Stock Analysis launcher is still starting. Try opening it again shortly.")
            time.sleep(0.25)


def _stop_child(process):
    if process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=3)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=3)


def _start(checkout, runtime, port, environment, *, source_fingerprint, supervision=None):
    foreground = supervision is not None
    with tempfile.NamedTemporaryFile(prefix=f"port-{port}-", suffix=".log", dir=runtime, delete=False) as log:
        process = subprocess.Popen(
            [sys.executable, "-B", "-m", "streamlit", "run", "src/dashboard.py",
             "--server.address", HOST, "--server.port", str(port), "--server.headless", "true",
             "--server.showEmailPrompt", "false", "--browser.gatherUsageStats", "false",
             "--client.toolbarMode", "viewer"],
            cwd=checkout, env=environment, stdin=subprocess.DEVNULL, stdout=log,
            stderr=subprocess.STDOUT, start_new_session=not foreground,
        )
    ready = False
    try:
        deadline = time.monotonic() + START_TIMEOUT
        while time.monotonic() < deadline and process.poll() is None:
            if _same_app(checkout, port, pid=process.pid, log=Path(log.name)):
                if _source_fingerprint(checkout) != source_fingerprint:
                    raise LaunchError("Stock Analysis source changed during launch. Open it again to load the current code.")
                record = dict(port=port, pid=process.pid, log=Path(log.name).name,
                              source_fingerprint=source_fingerprint)
                if foreground:
                    # A warm launch can verify the original controller is still supervising this child.
                    controller_log = supervision.enter_context(Path(log.name).open("rb"))
                    record.update(controller_pid=os.getpid(), controller_log_fd=controller_log.fileno())
                _listener_record(runtime, foreground).write_text(json.dumps(record))
                ready = True
                return process
            time.sleep(0.25)
        raise LaunchError(f"Stock Analysis did not pass its health check on port {port}. Log at {log.name}")
    finally:
        if not ready:
            _stop_child(process)


def _start_page(checkout):
    """Use only the verified Local Research list for a personalized return visit."""
    if not (checkout / "outputs/local/personal-research-lists/local.json").is_file():
        return DISCOVER
    try:
        from src.personal_research_list import load_research_list
        if load_research_list("local", project_root=checkout):
            return "/?mode=research&page=monitor"
    except (ValueError, ImportError, OSError):
        # Discover keeps recovery and company search available for an unreadable list.
        pass
    return DISCOVER


def _open_discover(url):
    try:
        subprocess.run(["/usr/bin/open", url], check=True, timeout=10)
    except (OSError, subprocess.SubprocessError) as error:
        raise LaunchError(f"The app is running. Open {url} in your browser.") from error


def _wait_in_foreground(process):
    print("Keep this window open while using Stock Analysis. Press Control-C to stop this instance.", flush=True)
    try:
        result = process.wait()
    except KeyboardInterrupt:
        return
    if result:
        raise LaunchError(f"The Stock Analysis process exited with status {result}.")


def main(*, open_browser=True, foreground=False):
    if sys.version_info < (3, 10):
        raise LaunchError("Stock Analysis needs Python 3.10 or later.")
    checkout = Path(__file__).resolve().parents[1]
    runtime = _runtime_dir(checkout)
    process = None
    supervision = ExitStack()
    try:
        with (runtime / "launch.lock").open("a") as lock:
            _acquire(lock)
            source_fingerprint = _source_fingerprint(checkout)
            port = _recorded_port(checkout, runtime, source_fingerprint=source_fingerprint, foreground=foreground)
            if port is None:
                port = next((candidate for candidate in PORTS if not _listeners(candidate) and _free(candidate)), None)
                if port is None:
                    raise LaunchError(f"Ports {PORTS.start}–{PORTS.stop - 1} are occupied. Close one and reopen Stock Analysis.")
                if port != PORTS.start:
                    print(f"Port {PORTS.start} is occupied. Starting Stock Analysis on port {port}.", flush=True)
                environment = _local_environment(checkout, source_fingerprint=source_fingerprint)
                _check_installation(checkout, environment)
                process = _start(checkout, runtime, port, environment, source_fingerprint=source_fingerprint,
                                 supervision=supervision if foreground else None)
        url = f"http://{HOST}:{port}{_start_page(checkout)}"
        print(f"Stock Analysis is ready at {url}", flush=True)
        if open_browser:
            try:
                _open_discover(url)
            except LaunchError as error:
                if not foreground or process is None:
                    raise
                print(f"Stock Analysis: {error}", file=sys.stderr, flush=True)
        if foreground and process is not None:
            _wait_in_foreground(process)
    finally:
        supervision.close()
        if foreground and process is not None:
            _stop_child(process)


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--no-open", action="store_true", help="Wait for health and print the URL without opening a browser.")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--foreground", dest="foreground", action="store_true", help="Start or reopen a supervised instance.")
    mode.add_argument("--detached", dest="foreground", action="store_false", help="Start or reopen a background instance.")
    parser.set_defaults(foreground=False)
    args = parser.parse_args()
    try:
        main(open_browser=not args.no_open, foreground=args.foreground)
    except KeyboardInterrupt:
        sys.exit(130)
    except (LaunchError, OSError, subprocess.SubprocessError) as error:
        print(f"Stock Analysis: {error}", file=sys.stderr)
        sys.exit(1)
