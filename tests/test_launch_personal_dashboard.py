import json
import os
from pathlib import Path
import subprocess
from types import SimpleNamespace
from unittest.mock import Mock, call

import pytest

from scripts import launch_personal_dashboard as launcher
from test_personal_research_list import add_reviewed


CHECKOUT = Path(launcher.__file__).resolve().parents[1]
SOURCE_FINGERPRINT = "a" * 64


@pytest.fixture
def launch_checkout(tmp_path, monkeypatch):
    # main() resolves the personal list relative to the launcher, independently of its runtime files.
    checkout = tmp_path.resolve() / "checkout"
    script = checkout / "scripts" / "launch_personal_dashboard.py"
    script.parent.mkdir(parents=True)
    monkeypatch.setattr(launcher, "__file__", str(script))
    monkeypatch.setenv("STOCK_RESEARCH_ACCESS_MODE", "local")
    monkeypatch.delenv("STOCK_RESEARCH_WORKSPACE_CONFIG", raising=False)
    monkeypatch.delenv("STOCK_RESEARCH_WORKSPACE_ID", raising=False)
    return checkout


@pytest.fixture(params=["discover", "monitor"])
def start_page(launch_checkout, request):
    if request.param == "monitor":
        add_reviewed(launch_checkout, "NEM")
    return request.param


@pytest.fixture
def private_runtime(tmp_path, monkeypatch, launch_checkout):
    monkeypatch.setattr(launcher, "_runtime_dir", Mock(return_value=tmp_path))
    monkeypatch.setattr(launcher, "_acquire", Mock())
    monkeypatch.setattr(launcher, "_source_fingerprint", Mock(return_value=SOURCE_FINGERPRINT))
    return tmp_path


@pytest.mark.parametrize("port", [8509, 8510])
def test_cold_launch_opens_discover_only_after_its_loopback_child_is_verified(
    port, launch_checkout, private_runtime, monkeypatch
):
    child = Mock(pid=4213)
    child.poll.return_value = None
    probe = Mock(return_value=True)
    popen = Mock(return_value=child)
    open_url = f"http://127.0.0.1:{port}/?mode=research&page=discover"
    # The parent launches from hosted mode, which cannot use the local list for routing.
    add_reviewed(launch_checkout, "NEM")

    def run_command(args, **kwargs):
        if args[0] == "/usr/bin/open":
            log = Path(popen.call_args.kwargs["stdout"].name)
            probe.assert_called_once_with(launch_checkout, port, pid=child.pid, log=log)
            assert json.loads((private_runtime / "listener.json").read_text()) == {
                "port": port, "pid": child.pid, "log": log.name, "source_fingerprint": SOURCE_FINGERPRINT,
            }
        return subprocess.CompletedProcess(args, 0)

    run = Mock(side_effect=run_command)
    monkeypatch.setattr(launcher, "_same_app", probe)
    monkeypatch.setattr(launcher, "_listeners", Mock(return_value={}))
    monkeypatch.setattr(launcher, "_free", Mock(side_effect=lambda candidate: candidate == port))
    monkeypatch.setattr(launcher.subprocess, "run", run)
    monkeypatch.setattr(launcher.subprocess, "Popen", popen)
    monkeypatch.setenv("STOCK_RESEARCH_ACCESS_MODE", "hosted")
    monkeypatch.setenv("STOCK_RESEARCH_WORKSPACE_CONFIG", "/unrelated/workspace.json")
    monkeypatch.setenv("STOCK_RESEARCH_WORKSPACE_ID", "unrelated")

    launcher.main()

    launcher._free.assert_has_calls([call(candidate) for candidate in range(8509, port + 1)])
    popen.assert_called_once()
    args, = popen.call_args.args
    options = popen.call_args.kwargs
    assert args[:6] == [launcher.sys.executable, "-B", "-m", "streamlit", "run", "src/dashboard.py"]
    assert args[args.index("--server.address") + 1] == "127.0.0.1"
    assert args[args.index("--server.port") + 1] == str(port)
    assert options["cwd"] == launch_checkout
    assert options["stdin"] == subprocess.DEVNULL
    assert options["stderr"] == subprocess.STDOUT
    assert options["start_new_session"] is True
    assert Path(options["stdout"].name).parent == private_runtime
    assert options["env"]["STOCK_RESEARCH_ACCESS_MODE"] == "local"
    assert options["env"]["STOCK_RESEARCH_DATA_PROFILE"] == "local"
    assert options["env"]["STOCK_RESEARCH_LAUNCH_FINGERPRINT"] == SOURCE_FINGERPRINT
    assert options["env"]["PYTHONPATH"] == str(launch_checkout)
    assert "STOCK_RESEARCH_WORKSPACE_CONFIG" not in options["env"]
    assert "STOCK_RESEARCH_WORKSPACE_ID" not in options["env"]
    assert run.call_args_list == [
        call(
            [launcher.sys.executable, "-B", "-c", "import streamlit; import src.dashboard"],
            cwd=launch_checkout, env=options["env"], capture_output=True, text=True, timeout=20,
        ),
        call(["/usr/bin/open", open_url], check=True, timeout=10),
    ]
    child.terminate.assert_not_called()


def test_reuses_only_a_verified_streamlit_listener_in_this_checkout(
    launch_checkout, private_runtime, start_page, monkeypatch
):
    port = 8509
    log = private_runtime / f"port-{port}-verified.log"
    log.touch()
    (private_runtime / "listener.json").write_text(json.dumps({
        "port": port, "pid": 4213, "log": log.name, "source_fingerprint": SOURCE_FINGERPRINT,
    }))
    (private_runtime / "foreground-listener.json").write_text(json.dumps({
        "port": 8510, "pid": 735, "log": "port-8510-foreground.log",
        "controller_pid": 792, "controller_log_fd": 17,
    }))
    listener = f"p4213\nn127.0.0.1:{port}\n"
    process_details = Mock(side_effect=[
        listener,
        f"p4213\nn{launch_checkout}\n",
        f"p4213\nn{log}\n",
        listener,
    ])
    health = Mock()
    health.getresponse.return_value = SimpleNamespace(status=200, read=Mock(return_value=b"ok\n"))
    open_browser = Mock()
    popen = Mock()
    find_free_port = Mock()
    monkeypatch.setattr(launcher, "_system_output", process_details)
    monkeypatch.setattr(launcher.http.client, "HTTPConnection", Mock(return_value=health))
    monkeypatch.setattr(launcher, "_free", find_free_port)
    monkeypatch.setattr(launcher.subprocess, "run", open_browser)
    monkeypatch.setattr(launcher.subprocess, "Popen", popen)

    launcher.main()

    list_port = call([launcher.LSOF, "-nP", "-a", f"-iTCP:{port}", "-sTCP:LISTEN", "-Fpn"])
    assert process_details.call_args_list == [
        list_port,
        call([launcher.LSOF, "-a", "-p", "4213", "-d", "cwd", "-Fn"]),
        call([launcher.LSOF, "-a", "-p", "4213", "-d", "1", "-Fn"]),
        list_port,
    ]
    health.request.assert_called_once_with("GET", "/_stcore/health")
    health.close.assert_called_once_with()
    open_browser.assert_called_once_with(
        ["/usr/bin/open", f"http://127.0.0.1:8509/?mode=research&page={start_page}"], check=True, timeout=10
    )
    popen.assert_not_called()
    find_free_port.assert_not_called()


def test_occupied_ports_report_without_starting_or_opening_any_app(private_runtime, monkeypatch):
    listeners = Mock(side_effect=lambda port: {997: {f"127.0.0.1:{port}"}})
    find_free_port = Mock()
    run = Mock()
    popen = Mock()
    monkeypatch.setattr(launcher, "_listeners", listeners)
    monkeypatch.setattr(launcher, "_free", find_free_port)
    monkeypatch.setattr(launcher.subprocess, "run", run)
    monkeypatch.setattr(launcher.subprocess, "Popen", popen)

    with pytest.raises(launcher.LaunchError, match="Ports 8509–8513 are occupied"):
        launcher.main()

    assert listeners.call_args_list == [call(port) for port in launcher.PORTS]
    find_free_port.assert_not_called()
    run.assert_not_called()
    popen.assert_not_called()


def test_missing_dependency_reports_installation_path_before_starting(
    launch_checkout, private_runtime, monkeypatch
):
    run = Mock(return_value=subprocess.CompletedProcess(
        args=[], returncode=1, stderr="ModuleNotFoundError: No module named 'streamlit'",
    ))
    popen = Mock()
    monkeypatch.setattr(launcher, "_listeners", Mock(return_value={}))
    monkeypatch.setattr(launcher, "_free", Mock(return_value=True))
    monkeypatch.setattr(launcher.subprocess, "run", run)
    monkeypatch.setattr(launcher.subprocess, "Popen", popen)

    with pytest.raises(launcher.LaunchError, match="selected Python is missing streamlit") as error:
        launcher.main()

    assert str(launch_checkout / "requirements.txt") in str(error.value)
    assert launcher.sys.executable in str(error.value)
    run.assert_called_once()
    assert run.call_args.args[0][:2] == [launcher.sys.executable, "-B"]
    popen.assert_not_called()


@pytest.mark.parametrize("status,body", [(404, b"ok"), (200, b""), (200, b"wrong")])
def test_health_check_rejects_missing_or_incorrect_response(status, body, monkeypatch):
    connection = Mock()
    connection.getresponse.return_value = SimpleNamespace(status=status, read=Mock(return_value=body))
    connect = Mock(return_value=connection)
    monkeypatch.setattr(launcher.http.client, "HTTPConnection", connect)

    assert launcher._healthy(8509) is False
    connect.assert_called_once_with("127.0.0.1", 8509, timeout=1)
    connection.request.assert_called_once_with("GET", "/_stcore/health")
    connection.close.assert_called_once_with()


def test_health_check_handles_connection_failure(monkeypatch):
    connection = Mock()
    connection.request.side_effect = OSError("connection unavailable")
    monkeypatch.setattr(launcher.http.client, "HTTPConnection", Mock(return_value=connection))

    assert launcher._healthy(8509) is False
    connection.close.assert_called_once_with()


@pytest.mark.parametrize("address", ["*:8509", "[::1]:8509"])
def test_healthy_non_exact_loopback_listener_is_not_reused(address, private_runtime, monkeypatch):
    health = Mock(return_value=True)
    monkeypatch.setattr(launcher, "_listeners", Mock(return_value={997: {address}}))
    monkeypatch.setattr(launcher, "_healthy", health)

    assert launcher._same_app(CHECKOUT, 8509, pid=997, log=private_runtime / "port-8509-app.log") is False
    health.assert_not_called()


def test_health_of_a_different_process_cannot_start_the_browser(private_runtime, monkeypatch):
    child = Mock(pid=4213)
    child.poll.return_value = None
    listener = Mock(side_effect=[{}, {997: {"127.0.0.1:8509"}}])
    monotonic = Mock(side_effect=[0, 1, launcher.START_TIMEOUT])
    run = Mock(return_value=subprocess.CompletedProcess(args=[], returncode=0))
    monkeypatch.setattr(launcher, "_listeners", listener)
    monkeypatch.setattr(launcher, "_free", Mock(return_value=True))
    monkeypatch.setattr(launcher, "time", SimpleNamespace(monotonic=monotonic, sleep=Mock()))
    monkeypatch.setattr(launcher.subprocess, "run", run)
    monkeypatch.setattr(launcher.subprocess, "Popen", Mock(return_value=child))

    with pytest.raises(launcher.LaunchError, match="did not pass its health check on port 8509") as error:
        launcher.main()

    assert str(private_runtime) in str(error.value)
    assert listener.call_args_list == [call(8509), call(8509)]
    assert not (private_runtime / "listener.json").exists()
    child.terminate.assert_called_once_with()
    child.wait.assert_called_once_with(timeout=3)
    run.assert_called_once()
    assert run.call_args.args[0][0] == launcher.sys.executable


@pytest.mark.parametrize(
    "foreign_checkout",
    [False, True],
)
def test_unrelated_app_on_loopback_is_not_reused(foreign_checkout, private_runtime, monkeypatch):
    checkout = private_runtime if foreign_checkout else CHECKOUT
    log = private_runtime / "port-8509-app.log"
    monkeypatch.setattr(launcher, "_listeners", Mock(return_value={4213: {"127.0.0.1:8509"}}))
    monkeypatch.setattr(launcher, "_system_output", Mock(side_effect=[
        f"n{checkout}\n", f"n{private_runtime / 'unrelated.log'}\n",
    ]))
    health = Mock(return_value=True)
    monkeypatch.setattr(launcher, "_healthy", health)

    assert launcher._same_app(CHECKOUT, 8509, pid=4213, log=log) is False
    health.assert_not_called()


@pytest.mark.parametrize("invalid", [{"port": 8500}, {"pid": True}, {"log": "../port-8509-app.log"}])
def test_invalid_private_listener_record_is_ignored(invalid, private_runtime, monkeypatch):
    record = {
        "port": 8509, "pid": 4213, "log": "port-8509-app.log", "source_fingerprint": SOURCE_FINGERPRINT,
        **invalid,
    }
    (private_runtime / "listener.json").write_text(json.dumps(record))
    verify = Mock()
    monkeypatch.setattr(launcher, "_same_app", verify)

    assert launcher._recorded_port(CHECKOUT, private_runtime, source_fingerprint=SOURCE_FINGERPRINT) is None
    verify.assert_not_called()


@pytest.mark.parametrize("stale_fingerprint", [{}, {"source_fingerprint": "b" * 64}])
def test_stale_or_legacy_listener_record_is_skipped_without_reusing_or_stopping_it(
    stale_fingerprint, launch_checkout, private_runtime, monkeypatch
):
    (private_runtime / "listener.json").write_text(json.dumps({
        "port": 8509, "pid": 4213, "log": "port-8509-app.log", **stale_fingerprint,
    }))
    listeners = Mock(side_effect=[{4213: {"127.0.0.1:8509"}}, {}])
    verify = Mock()
    start = Mock()
    stop = Mock()
    monkeypatch.setattr(launcher, "_same_app", verify)
    monkeypatch.setattr(launcher, "_listeners", listeners)
    monkeypatch.setattr(launcher, "_free", Mock(return_value=True))
    monkeypatch.setattr(launcher, "_check_installation", Mock())
    monkeypatch.setattr(launcher, "_start", start)
    monkeypatch.setattr(launcher, "_stop_child", stop)

    launcher.main(open_browser=False)

    start.assert_called_once_with(launch_checkout, private_runtime, 8510,
                                  launcher._local_environment(launch_checkout, source_fingerprint=SOURCE_FINGERPRINT),
                                  source_fingerprint=SOURCE_FINGERPRINT, supervision=None)
    verify.assert_not_called()
    stop.assert_not_called()


def test_source_fingerprint_tracks_file_contents_and_paths_without_private_files(tmp_path):
    module = tmp_path / "src" / "providers" / "source.py"
    module.parent.mkdir(parents=True)
    module.write_text("VALUE = 1\n")
    manifest = tmp_path / "requirements.txt"
    manifest.write_text("streamlit==1.62.0\n")
    initial = launcher._source_fingerprint(tmp_path)
    original_stat = module.stat()

    for path in (tmp_path / ".streamlit/secrets.toml", tmp_path / "outputs/local/saved.py"):
        path.parent.mkdir(parents=True)
        path.write_text("private data")
    assert launcher._source_fingerprint(tmp_path) == initial

    module.write_text("VALUE = 2\n")
    os.utime(module, ns=(original_stat.st_atime_ns, original_stat.st_mtime_ns))
    changed = launcher._source_fingerprint(tmp_path)
    assert changed != initial

    module.rename(module.with_name("renamed.py"))
    renamed = launcher._source_fingerprint(tmp_path)
    assert renamed != changed

    manifest.write_text("streamlit==1.63.0\n")
    assert launcher._source_fingerprint(tmp_path) != renamed


def test_source_change_during_start_stops_only_new_child_and_does_not_open_browser(private_runtime, monkeypatch):
    child = Mock(pid=4213)
    child.poll.return_value = None
    launcher._source_fingerprint.side_effect = [SOURCE_FINGERPRINT, "b" * 64]
    monkeypatch.setattr(launcher, "_listeners", Mock(return_value={}))
    monkeypatch.setattr(launcher, "_free", Mock(return_value=True))
    monkeypatch.setattr(launcher, "_check_installation", Mock())
    monkeypatch.setattr(launcher, "_same_app", Mock(return_value=True))
    monkeypatch.setattr(launcher.subprocess, "Popen", Mock(return_value=child))
    browser = Mock()
    monkeypatch.setattr(launcher, "_open_discover", browser)

    with pytest.raises(launcher.LaunchError, match="source changed during launch"):
        launcher.main()

    child.terminate.assert_called_once_with()
    child.wait.assert_called_once_with(timeout=3)
    assert not (private_runtime / "listener.json").exists()
    browser.assert_not_called()


def test_no_open_prints_start_url_without_opening_a_browser(private_runtime, start_page, monkeypatch, capsys):
    run = Mock()
    monkeypatch.setattr(launcher, "_recorded_port", Mock(return_value=8510))
    monkeypatch.setattr(launcher.subprocess, "run", run)

    launcher.main(open_browser=False)

    assert capsys.readouterr().out.strip() == (
        f"Stock Analysis is ready at http://127.0.0.1:8510/?mode=research&page={start_page}"
    )
    run.assert_not_called()


@pytest.mark.parametrize("open_browser", [True, False])
def test_foreground_launch_owns_its_child_and_preserves_detached_listener(
    open_browser, launch_checkout, private_runtime, start_page, monkeypatch, capsys
):
    detached_record = b'{"port": 8509, "pid": 997, "log": "port-8509-detached.log"}'
    record_path = private_runtime / "listener.json"
    record_path.write_bytes(detached_record)
    recorded_port = Mock(wraps=launcher._recorded_port)
    listeners = Mock(side_effect=[{997: {"127.0.0.1:8509"}}, {}])
    find_port = Mock(return_value=True)
    verify = Mock(return_value=True)
    child = Mock(pid=4213)
    child.poll.return_value = None
    popen = Mock(return_value=child)
    expected_url = f"http://127.0.0.1:8510/?mode=research&page={start_page}"
    controller_descriptors = []

    def open_discover(url):
        assert launcher._acquire.call_args.args[0].closed

    browser = Mock(side_effect=open_discover)

    def wait_for_child():
        assert launcher._acquire.call_args.args[0].closed
        assert record_path.read_bytes() == detached_record
        foreground_record = json.loads((private_runtime / "foreground-listener.json").read_text())
        log = Path(popen.call_args.kwargs["stdout"].name)
        assert foreground_record["port"] == 8510
        assert foreground_record["pid"] == child.pid
        assert foreground_record["log"] == log.name
        assert foreground_record["source_fingerprint"] == SOURCE_FINGERPRINT
        assert foreground_record["controller_pid"] == os.getpid()
        controller_fd = foreground_record["controller_log_fd"]
        assert os.path.samestat(log.stat(), os.fstat(controller_fd))
        controller_descriptors.append(controller_fd)
        if open_browser:
            browser.assert_called_once_with(expected_url)
        else:
            browser.assert_not_called()
        child.poll.return_value = 0
        return 0

    child.wait.side_effect = wait_for_child
    monkeypatch.setattr(launcher, "_recorded_port", recorded_port)
    monkeypatch.setattr(launcher, "_listeners", listeners)
    monkeypatch.setattr(launcher, "_free", find_port)
    monkeypatch.setattr(launcher, "_same_app", verify)
    monkeypatch.setattr(launcher, "_open_discover", browser)
    monkeypatch.setattr(launcher.subprocess, "run", Mock(return_value=subprocess.CompletedProcess([], 0)))
    monkeypatch.setattr(launcher.subprocess, "Popen", popen)

    launcher.main(open_browser=open_browser, foreground=True)

    controller_fd, = controller_descriptors
    with pytest.raises(OSError):
        os.fstat(controller_fd)
    recorded_port.assert_called_once_with(launch_checkout, private_runtime, source_fingerprint=SOURCE_FINGERPRINT,
                                          foreground=True)
    assert listeners.call_args_list == [call(8509), call(8510)]
    find_port.assert_called_once_with(8510)
    popen.assert_called_once()
    args, = popen.call_args.args
    options = popen.call_args.kwargs
    assert args[args.index("--server.address") + 1] == "127.0.0.1"
    assert args[args.index("--server.port") + 1] == "8510"
    assert options["start_new_session"] is False
    verify.assert_called_once_with(launch_checkout, 8510, pid=child.pid, log=Path(options["stdout"].name))
    assert record_path.read_bytes() == detached_record
    assert f"Stock Analysis is ready at {expected_url}" in capsys.readouterr().out
    child.wait.assert_called_once_with()
    child.terminate.assert_not_called()
    child.kill.assert_not_called()


def test_reopening_verified_foreground_app_only_opens_its_url(
    launch_checkout, private_runtime, start_page, monkeypatch
):
    log = private_runtime / "port-8510-foreground.log"
    log.touch()
    foreground_record = {
        "port": 8510, "pid": 4213, "log": log.name, "controller_pid": 775, "controller_log_fd": 17,
        "source_fingerprint": SOURCE_FINGERPRINT,
    }
    foreground_path = private_runtime / "foreground-listener.json"
    foreground_path.write_text(json.dumps(foreground_record))
    detached_path = private_runtime / "listener.json"
    detached_path.write_text(json.dumps({"port": 8509, "pid": 997, "log": "port-8509-detached.log"}))
    child_identity = Mock(return_value=True)
    controller_output = Mock(return_value=f"p775\nf17\nn{log}\n")
    find_port, start, browser, wait, stop = (Mock() for _ in range(5))
    monkeypatch.setattr(launcher, "_same_app", child_identity)
    monkeypatch.setattr(launcher, "_system_output", controller_output)
    monkeypatch.setattr(launcher, "_free", find_port)
    monkeypatch.setattr(launcher, "_start", start)
    monkeypatch.setattr(launcher, "_open_discover", browser)
    monkeypatch.setattr(launcher, "_wait_in_foreground", wait)
    monkeypatch.setattr(launcher, "_stop_child", stop)

    launcher.main(foreground=True)

    child_identity.assert_called_once_with(launch_checkout, 8510, pid=4213, log=log)
    controller_output.assert_any_call([launcher.LSOF, "-a", "-p", "775", "-d", "17", "-Fn"])
    browser.assert_called_once_with(f"http://127.0.0.1:8510/?mode=research&page={start_page}")
    find_port.assert_not_called()
    start.assert_not_called()
    wait.assert_not_called()
    stop.assert_not_called()
    assert json.loads(foreground_path.read_text()) == foreground_record
    assert json.loads(detached_path.read_text())["pid"] == 997


@pytest.mark.parametrize("controller_has_different_log", [False, True])
def test_foreground_record_is_rejected_when_controller_no_longer_holds_log(
    controller_has_different_log, private_runtime, monkeypatch
):
    record = {
        "port": 8510, "pid": 4213, "log": "port-8510-foreground.log",
        "controller_pid": 775, "controller_log_fd": 17,
        "source_fingerprint": SOURCE_FINGERPRINT,
    }
    (private_runtime / "foreground-listener.json").write_text(json.dumps(record))
    child_identity = Mock(return_value=True)
    output = f"p775\nf17\nn{private_runtime / 'other.log'}\n" if controller_has_different_log else ""
    monkeypatch.setattr(launcher, "_same_app", child_identity)
    monkeypatch.setattr(launcher, "_system_output", Mock(return_value=output))

    assert launcher._recorded_port(CHECKOUT, private_runtime, source_fingerprint=SOURCE_FINGERPRINT,
                                   foreground=True) is None


@pytest.mark.parametrize("stage", ["waiting", "opening"])
def test_foreground_interrupt_stops_only_its_own_child(stage, private_runtime, monkeypatch):
    child = Mock(pid=4213)
    child.poll.return_value = None
    browser = Mock()
    start = Mock(return_value=child)
    if stage == "waiting":
        child.wait.side_effect = [KeyboardInterrupt, 0]
    else:
        browser.side_effect = KeyboardInterrupt
    monkeypatch.setattr(launcher, "_listeners", Mock(return_value={}))
    monkeypatch.setattr(launcher, "_free", Mock(return_value=True))
    monkeypatch.setattr(launcher, "_check_installation", Mock())
    monkeypatch.setattr(launcher, "_start", start)
    monkeypatch.setattr(launcher, "_open_discover", browser)

    if stage == "opening":
        with pytest.raises(KeyboardInterrupt):
            launcher.main(foreground=True)
        child.wait.assert_called_once_with(timeout=3)
    else:
        launcher.main(foreground=True)
        assert child.wait.call_args_list == [call(), call(timeout=3)]

    start.assert_called_once()
    child.terminate.assert_called_once_with()
    child.kill.assert_not_called()
    assert not (private_runtime / "listener.json").exists()


def test_cli_lists_foreground_detached_and_no_open_flags():
    result = subprocess.run(
        [launcher.sys.executable, "-B", launcher.__file__, "--help"],
        capture_output=True, text=True, check=True,
    )

    assert "--foreground" in result.stdout
    assert "--detached" in result.stdout
    assert "--no-open" in result.stdout


@pytest.mark.parametrize("reason", ["updated", "legacy", "unreadable"])
def test_stale_dashboard_shows_restart_before_any_research_access(monkeypatch, reason):
    from streamlit.testing.v1 import AppTest
    from src import observation_recency, personal_research_list_ui

    monkeypatch.setenv("STOCK_RESEARCH_ACCESS_MODE", "local")
    monkeypatch.setenv("STOCK_RESEARCH_DATA_PROFILE", "local")
    monkeypatch.delenv("STOCK_RESEARCH_LAUNCH_FINGERPRINT", raising=False)
    if reason == "legacy":
        monkeypatch.delattr(observation_recency, "load_monitor_price_evidence")
    else:
        monkeypatch.setenv("STOCK_RESEARCH_LAUNCH_FINGERPRINT", SOURCE_FINGERPRINT)
        if reason == "unreadable":
            monkeypatch.setattr(launcher, "_source_fingerprint", Mock(side_effect=OSError("source unavailable")))
    read = Mock(side_effect=AssertionError("Stale process reached the private profile"))
    monkeypatch.setattr(personal_research_list_ui, "check_saved_filing_inbox", read)
    app = AppTest.from_file(str(CHECKOUT / "src/dashboard.py"))
    app.query_params.update(mode="research", page="monitor")
    app.run(timeout=30)
    assert not app.exception and not app.button
    assert any("Open-Stock-Analysis.command" in node.value for node in app.markdown)
    assert any("Reopen Stock Analysis" in node.value for node in app.title)
    read.assert_not_called()


def test_current_dashboard_rechecks_launch_fingerprint_on_rerun(monkeypatch):
    from streamlit.testing.v1 import AppTest

    monkeypatch.setenv("STOCK_RESEARCH_ACCESS_MODE", "local")
    monkeypatch.setenv("STOCK_RESEARCH_DATA_PROFILE", "local")
    monkeypatch.setenv("STOCK_RESEARCH_LAUNCH_FINGERPRINT", launcher._source_fingerprint(CHECKOUT))
    app = AppTest.from_file(str(CHECKOUT / "src/dashboard.py"))
    app.query_params.update(mode="research", page="discover")
    app.run(timeout=45)
    assert not app.exception and any(b.label == "Search company" for b in app.button)
    monkeypatch.setattr(launcher, "_source_fingerprint", Mock(return_value="b" * 64))
    app.run(timeout=30)
    assert not app.exception and not app.button
    assert any("Open-Stock-Analysis.command" in node.value for node in app.markdown)
