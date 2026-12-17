"""Only a fixed, bounded native --help helper may be launched."""
import subprocess

import pytest

from bambu_mcp.cli_info import inspect_cli


HELP = b"BambuStudio-02.08.04.57\nUsage: bambu-studio [ OPTIONS ] [ file.3mf ... ]\n --help Show help\n --slice 0 Slice plate\n --export-3mf file Export project\n"


@pytest.fixture
def exe(tmp_path):
    path = tmp_path / "bambu-studio.exe"
    path.write_bytes(b"MZ-fixture-only")
    return path


def fake_helper(monkeypatch, output=HELP, exit_code=0, timeout=False):
    import bambu_mcp.cli_info as cli
    calls = []
    class Helper:
        pid = 54321
        returncode = None
        killed = False
        def wait(self, timeout=None):
            if timeout is not None and not self.killed and timeout_failure:
                raise subprocess.TimeoutExpired("fixture helper", timeout)
            self.returncode = -9 if self.killed else exit_code
            return self.returncode
        def kill(self):
            self.killed = True
    timeout_failure = timeout
    helper = Helper()
    def spawn(args, **kwargs):
        calls.append((args, kwargs))
        kwargs["stdout"].write(output)
        kwargs["stdout"].flush()
        return helper
    monkeypatch.setattr(cli.subprocess, "Popen", spawn)
    return helper, calls


def test_help_executes_exact_executable_and_only_help_without_shell(exe, monkeypatch):
    helper, calls = fake_helper(monkeypatch)
    result = inspect_cli(str(exe))
    assert calls[0][0] == [str(exe), "--help"]
    assert calls[0][1]["shell"] is False
    assert calls[0][1]["creationflags"] == subprocess.CREATE_NO_WINDOW
    assert calls[0][1]["stdin"] == subprocess.DEVNULL
    assert result["status"] == "verified"
    assert result["evidence"] == "native_cli_help_only"
    assert result["supported_options"] == ["--export-3mf", "--help", "--slice"]
    assert result["reported_versions"] == ["02.08.04.57"]
    assert not helper.killed
    assert result["gui_control_verified"] is False
    assert result["slicing_verified"] is False


@pytest.mark.parametrize("path", ["bambu-studio.exe", "", "C:/definitely-absent/bambu-studio.exe"])
def test_invalid_or_absent_executable_does_not_launch(path, monkeypatch):
    _, calls = fake_helper(monkeypatch)
    with pytest.raises(ValueError):
        inspect_cli(path)
    assert calls == []


def test_non_exe_file_is_rejected_before_launch(tmp_path, monkeypatch):
    path = tmp_path / "bambu-studio.txt"
    path.write_text("not executable")
    _, calls = fake_helper(monkeypatch)
    with pytest.raises(ValueError, match="EXE"):
        inspect_cli(str(path))
    assert calls == []


def test_wrong_executable_name_is_rejected_before_launch(tmp_path, monkeypatch):
    path = tmp_path / "wrong_name.exe"
    path.write_bytes(b"MZ-fixture-only")
    _, calls = fake_helper(monkeypatch)
    with pytest.raises(ValueError, match="bambu-studio.exe"):
        inspect_cli(str(path))
    assert calls == []


def test_nonzero_exit_never_qualifies_help(exe, monkeypatch):
    fake_helper(monkeypatch, exit_code=2)
    result = inspect_cli(str(exe))
    assert result["status"] == "failed"
    assert result["exit_code"] == 2
    assert result["supported_options"] == []


def test_timeout_kills_only_created_helper_and_returns_unknown(exe, monkeypatch):
    helper, calls = fake_helper(monkeypatch, timeout=True)
    result = inspect_cli(str(exe))
    assert len(calls) == 1
    assert helper.killed
    assert result["status"] == "unknown"
    assert result["reason"] == "helper_timeout"
    assert result["helper_terminated"] is True
    assert result["timeout_seconds"] <= 20
    assert result["supported_options"] == []


def test_log_text_is_not_returned_or_mistaken_for_help(exe, monkeypatch):
    fake_helper(monkeypatch, output=b"private diagnostic data\n--slice potential-log-token\n")
    result = inspect_cli(str(exe))
    assert result["status"] == "unknown"
    assert result["reason"] == "help_not_recognized"
    assert result["supported_options"] == []
    assert "private diagnostic" not in str(result)


def test_oversize_output_is_not_parsed_or_returned(exe, monkeypatch):
    import bambu_mcp.cli_info as cli
    monkeypatch.setattr(cli, "MAX_HELP_BYTES", 32)
    fake_helper(monkeypatch, output=HELP * 100)
    result = inspect_cli(str(exe))
    assert result["status"] == "unknown"
    assert result["reason"] == "output_limit_exceeded"
    assert result["output_truncated"] is True
    assert result["supported_options"] == []


def test_spawn_failure_does_not_retry_or_leak_exception_log(exe, monkeypatch):
    import bambu_mcp.cli_info as cli
    calls = []
    def fail(*args, **kwargs):
        calls.append(args)
        raise OSError("unrelated private OS detail")
    monkeypatch.setattr(cli.subprocess, "Popen", fail)
    result = inspect_cli(str(exe))
    assert len(calls) == 1
    assert result["status"] == "failed"
    assert result["reason"] == "helper_start_failed"
    assert "unrelated private" not in str(result)


def test_unverified_timeout_cleanup_does_not_retry_or_claim_termination(exe, monkeypatch):
    helper, calls = fake_helper(monkeypatch, timeout=True)
    def cannot_kill():
        raise OSError("fixture cleanup failure")
    monkeypatch.setattr(helper, "kill", cannot_kill)
    result = inspect_cli(str(exe))
    assert len(calls) == 1
    assert result["status"] == "unknown"
    assert result["reason"] == "helper_termination_unverified"
    assert result["helper_terminated"] is False
    assert result["helper_exit_observed"] is False


def test_temporary_output_file_is_closed_after_normal_completion(exe, monkeypatch):
    _, calls = fake_helper(monkeypatch)
    inspect_cli(str(exe))
    assert calls[0][1]["stdout"].closed is True
