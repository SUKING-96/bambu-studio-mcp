"""Fixed native CLI --help probe; no project, slice, device or GUI control."""
from pathlib import Path
import json
import re
import subprocess
import tempfile


MAX_HELP_BYTES = 64 * 1024
HELP_TIMEOUT_SECONDS = 15
TERMINATION_TIMEOUT_SECONDS = 2


def inspect_cli(executable):
    """Run exactly one configured executable with only --help, without a window.

    Stdout/stderr go to a temporary file, not an unbounded in-memory pipe.
    Only bounded option names and version tokens from recognizable help return.
    A timeout terminates only the helper created by this invocation; no process
    inventory, process-name kill, application input, or automatic retry is used.
    """
    if not isinstance(executable, (str, Path)):
        raise ValueError("executable must be an absolute existing EXE path")
    path = Path(executable)
    if not path.is_absolute() or path.suffix.casefold() != ".exe" or not path.is_file():
        raise ValueError("executable must be an absolute existing EXE path")
    if path.name.casefold() != "bambu-studio.exe":
        raise ValueError("CLI help probe accepts only bambu-studio.exe")
    if not hasattr(subprocess, "CREATE_NO_WINDOW"):
        raise ValueError("native CLI help probe requires Windows CREATE_NO_WINDOW")
    result = {"schema_version": 1, "operation": "native_cli_help", "executable": str(path),
              "arguments": ["--help"], "status": "unknown", "reason": "help_not_recognized",
              "evidence": "native_cli_help_only", "helper_pid": None, "exit_code": None,
              "timeout_seconds": HELP_TIMEOUT_SECONDS, "helper_exit_observed": False,
              "helper_terminated": False, "output_bytes": 0, "output_truncated": False,
              "supported_options": [], "reported_versions": [],
              "gui_control_verified": False, "slicing_verified": False,
              "device_control_verified": False}
    # The Windows launcher can write result.json even for --help. Do not
    # overwrite a client's files or treat that receipt as CLI help text.
    with (tempfile.TemporaryDirectory(prefix="bambu-help-", ignore_cleanup_errors=True) as work,
          tempfile.TemporaryFile(mode="w+b") as capture):
        try:
            helper = subprocess.Popen([str(path), "--help"], stdin=subprocess.DEVNULL,
                                      stdout=capture, stderr=subprocess.STDOUT,
                                      cwd=work, shell=False, creationflags=subprocess.CREATE_NO_WINDOW)
        except OSError:
            result.update(status="failed", reason="helper_start_failed")
            return result
        result["helper_pid"] = helper.pid
        try:
            result["exit_code"] = helper.wait(timeout=HELP_TIMEOUT_SECONDS)
            result["helper_exit_observed"] = True
        except subprocess.TimeoutExpired:
            result["reason"] = "helper_timeout"
            try:
                helper.kill()
                result["exit_code"] = helper.wait(timeout=TERMINATION_TIMEOUT_SECONDS)
                result["helper_exit_observed"] = True
                result["helper_terminated"] = True
            except (OSError, subprocess.TimeoutExpired):
                result["reason"] = "helper_termination_unverified"
            return result
        receipt = Path(work, "result.json")
        if receipt.is_file() and not receipt.is_symlink():
            try:
                with receipt.open("rb") as stream:
                    data = stream.read(MAX_HELP_BYTES + 1)
                report = json.loads(data) if len(data) <= MAX_HELP_BYTES else None
                if isinstance(report, dict) and type(report.get("return_code")) is int:
                    result["native_result_code"] = report["return_code"]
            except (OSError, ValueError, RecursionError):
                pass
        capture.seek(0, 2)
        result["output_bytes"] = capture.tell()
        if result["output_bytes"] > MAX_HELP_BYTES:
            result.update(reason="output_limit_exceeded", output_truncated=True)
            return result
        if result["exit_code"] != 0:
            result.update(status="failed", reason="helper_nonzero_exit")
            return result
        capture.seek(0)
        output = capture.read(MAX_HELP_BYTES + 1).decode("utf-8", errors="replace")
    options = sorted(set(re.findall(r"(?m)^\s{0,12}(?:-[A-Za-z],?\s+)?(--[a-z][a-z0-9-]{0,63})(?=[\s=\[]|$)", output)))
    has_usage = re.search(r"(?im)^\s*usage\s*:", output)
    has_product = re.search(r"(?i)\bbambu[ -]?studio\b", output)
    if has_usage and has_product and "--help" in options:
        versions = sorted(set(re.findall(r"(?i)\bbambu[ -]?studio[^\r\n]{0,32}?\b(\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3})\b", output)))
        result.update(status="verified", reason="native_help_recognized",
                      supported_options=options[:256], reported_versions=versions[:8])
    return result
