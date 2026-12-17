"""A long-lived driver must not pin a pre-upgrade executable version."""
from copy import deepcopy
from types import SimpleNamespace

import pytest

from bambu_mcp.core import GuardError, Session
from bambu_mcp.windows import WindowsDriver
from test_core import FakeDesktop


@pytest.fixture
def scene():
    scene = SimpleNamespace(pid=8, started=123.5, pe_version="02.08.04.57",
                            stamp=(1, 2, 1000, 3, 4), pe_calls=0, error=None)
    driver = WindowsDriver.__new__(WindowsDriver)
    driver.exe = r"C:\Bambu\bambu-studio.exe"
    driver.version = "02.08.04.57"
    driver._controls = {}
    driver.gui = SimpleNamespace(IsWindow=lambda hwnd: True, IsWindowVisible=lambda hwnd: True,
        GetClassName=lambda hwnd: "wxWindowNR", GetForegroundWindow=lambda: 42,
        GetWindow=lambda hwnd, flag: 0, GetWindowText=lambda hwnd: "Studio")
    driver.process = SimpleNamespace(GetWindowThreadProcessId=lambda hwnd: (1, scene.pid))
    driver.psutil = SimpleNamespace(Process=lambda pid: SimpleNamespace(
        exe=lambda: driver.exe, create_time=lambda: scene.started))
    driver._window_lineage = lambda hwnd, pid: [{"hwnd": hwnd, "pid": pid,
        "rect": [0, 0, 800, 600], "client_rect": [0, 0, 800, 600],
        "enabled": True, "minimized": False}]
    driver._thread_context = lambda hwnd: {"focus": 0, "menu_owner": 0, "menu_active": False}
    driver._executable_identity = lambda: scene.stamp

    def get_version():
        scene.pe_calls += 1
        if scene.error:
            raise scene.error
        return scene.pe_version

    driver._get_version = get_version
    scene.driver = driver
    return scene


def test_unchanged_target_reuses_current_pe_metadata(scene):
    first = scene.driver._window(42)
    second = scene.driver._window(42)
    assert first["app_version"] == second["app_version"] == "02.08.04.57"
    assert scene.pe_calls == 1
    assert first["executable_file_identity"] == list(scene.stamp)
    assert first["app_version_source"] == "on_disk_PE_metadata_not_loaded_binary_verification"


@pytest.mark.parametrize("changed", ["pid", "started", "file_id", "size", "mtime", "ctime"])
def test_new_process_or_executable_change_refreshes_version(scene, changed):
    assert scene.driver._window(42)["app_version"] == "02.08.04.57"
    if changed == "pid": scene.pid = 9
    elif changed == "started": scene.started += 1
    else:
        stamp = list(scene.stamp)
        stamp[{"file_id": 1, "size": 2, "mtime": 3, "ctime": 4}[changed]] += 1
        scene.stamp = tuple(stamp)
    scene.pe_version = "02.09.02.65"
    after = scene.driver._window(42)
    assert after["app_version"] == "02.09.02.65"
    assert scene.driver.version == "02.09.02.65"
    assert scene.pe_calls == 2


def test_same_version_file_replacement_changes_observation_fingerprint(scene):
    from bambu_mcp.core import fingerprint
    before = {"window": scene.driver._window(42), "elements": []}
    scene.stamp = (1, 999, 1000, 3, 4)
    after = {"window": scene.driver._window(42), "elements": []}
    assert before["window"]["app_version"] == after["window"]["app_version"]
    assert fingerprint(before) != fingerprint(after)


def test_pe_read_failure_never_reuses_cached_verified_version(scene):
    assert scene.driver._window(42)["app_version"] == "02.08.04.57"
    scene.pid += 1
    scene.error = OSError("version resource unavailable")
    failed = scene.driver._window(42)
    assert failed["app_version"] is None
    assert scene.driver.version is None
    assert "unavailable" in failed["app_version_error"]
    scene.error = None
    scene.pe_version = "02.09.02.65"
    assert scene.driver._window(42)["app_version"] == "02.09.02.65"


def test_file_stat_failure_drops_old_version_without_native_input(scene):
    scene.driver._window(42)
    def failed_stat(): raise OSError("executable identity unavailable")
    scene.driver._executable_identity = failed_stat
    failed = scene.driver._window(42)
    assert failed["app_version"] is None
    assert failed["executable_file_identity"] is None
    assert "identity unavailable" in failed["app_version_error"]


def test_executable_replacement_during_pe_read_is_unknown(scene):
    def changing_version():
        scene.stamp = (1, 999, 1000, 9, 4)
        return "02.08.04.57"
    scene.driver._get_version = changing_version
    after = scene.driver._window(42)
    assert after["app_version"] is None
    assert "changed" in after["app_version_error"]


@pytest.mark.parametrize("version", [None, "02.09.02.66"])
def test_unknown_or_new_disk_version_cannot_execute_old_named_commands(scene, version):
    scene.pe_version = version
    if version is None: scene.error = OSError("PE resource missing")
    desktop = FakeDesktop()
    desktop.state["window"] = scene.driver._window(42)
    session = Session(desktop, mode="interactive")
    observation = session.observe(42, screenshot=True)
    with pytest.raises(GuardError, match="version"):
        session.act(observation["observation_id"], "command", command="open_project_dialog")
    assert desktop.events == []


def test_executable_change_between_observation_and_input_is_rejected(scene):
    desktop = FakeDesktop()
    original = desktop.observe
    def observe(hwnd, screenshot=False):
        state = original(hwnd, screenshot)
        state["window"] = scene.driver._window(hwnd)
        return state
    desktop.observe = observe
    session = Session(desktop, mode="interactive")
    observation = session.observe(42, screenshot=True)
    scene.stamp = (1, 999, 1000, 3, 4)
    scene.pe_version = "02.09.02.65"
    with pytest.raises(GuardError, match="changed"):
        session.act(observation["observation_id"], "command", command="open_project_dialog")
    assert desktop.events == []


def test_get_version_reads_current_executable_pe_metadata(monkeypatch, scene):
    import sys
    calls = []
    def metadata(path, query):
        calls.append((path, query))
        return {"FileVersionMS": (2 << 16) | 9, "FileVersionLS": (2 << 16) | 65}
    monkeypatch.setitem(sys.modules, "win32api", SimpleNamespace(GetFileVersionInfo=metadata))
    assert WindowsDriver._get_version(scene.driver) == "02.09.02.65"
    assert calls == [(scene.driver.exe, "\\")]


@pytest.mark.parametrize("ms,ls", [
    (True, 0), (0, False), (-1, 0), (0, 2**32), (1.5, 0), ("2", 0), (None, 0),
])
def test_malformed_pe_metadata_cannot_be_formatted_as_verified_version(monkeypatch, scene, ms, ls):
    import sys
    monkeypatch.setitem(sys.modules, "win32api", SimpleNamespace(
        GetFileVersionInfo=lambda *args: {"FileVersionMS": ms, "FileVersionLS": ls}))
    with pytest.raises(ValueError, match="invalid PE"):
        WindowsDriver._get_version(scene.driver)


def test_file_identity_includes_real_disk_stat_change(tmp_path):
    import os
    executable = tmp_path / "bambu-studio.exe"
    executable.write_bytes(b"placeholder; not executed")
    driver = WindowsDriver.__new__(WindowsDriver)
    driver.exe = str(executable)
    before = driver._executable_identity()
    os.utime(executable, ns=(10**18, 10**18))
    after = driver._executable_identity()
    assert len(before) == len(after) == 5
    assert before[2] == after[2] == len(executable.read_bytes())
    assert before[3] != after[3]
