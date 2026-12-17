"""Local file-in/file-out Bambu Studio jobs. No GUI, printer or arbitrary argv."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import time
import xml.etree.ElementTree as ET
import zipfile

from .projects import ProjectFiles, MODEL_SETTINGS, SETTINGS
from .slices import inspect_slice


NATIVE_VERSIONS = ("02.09.02.65",)
CLI_TIMEOUT = 240
MAX_RESULT = 4 * 1024**2


def check_version(executable):
    path = Path(executable)
    if (not path.is_absolute() or path.name.lower() != "bambu-studio.exe"
            or not path.is_file() or path.is_symlink()):
        raise ValueError("expected the configured absolute bambu-studio.exe")
    if os.name != "nt":
        raise ValueError("native jobs require Windows")
    import win32api
    info = win32api.GetFileVersionInfo(str(path), "\\")
    version = ".".join(f"{part:02d}" for key in ("FileVersionMS", "FileVersionLS")
                       for part in (info[key] >> 16, info[key] & 0xffff))
    if version not in NATIVE_VERSIONS:
        raise ValueError("native job has not been exercised with this Studio version: " + version)
    return path, version


def checked_root(parent):
    parent = Path(parent).absolute()
    # Preserve the final components until links/junctions have been rejected.
    for folder in (parent, *parent.parents):
        if folder.is_symlink() or folder.is_junction():
            raise ValueError("output root must not contain a link")
    parent.mkdir(parents=True, exist_ok=True)
    return parent


def safe_run_dir(parent, label):
    if not isinstance(label, str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,59}", label):
        raise ValueError("use a new run label, 1..60 letters, digits, underscores or hyphens")
    if re.fullmatch(r"(?i:aux|con|nul|prn|com\d|lpt\d)", label):
        raise ValueError("reserved run label")
    target = checked_root(parent) / label
    try:
        target.mkdir()
    except FileExistsError as exc:
        raise ValueError("run already exists; inspect its receipt, do not retry automatically") from exc
    return target


def verify_digest(expected, observed):
    if not isinstance(expected, str) or not re.fullmatch("[a-fA-F0-9]{64}", expected):
        raise ValueError("a full source SHA-256 is required")
    if expected.lower() != observed:
        raise ValueError("source SHA-256 changed; inspect the project again")


def strict_json(data):
    def distinct(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("duplicate JSON field")
            result[key] = value
        return result
    value = json.loads(data.decode("utf-8-sig"), object_pairs_hook=distinct)
    if not isinstance(value, dict):
        raise ValueError("expected a JSON object")
    return value


def check_project(archive):
    names = ProjectFiles._members(archive)
    for key, member in names.items():
        if archive.getinfo(member).orig_filename != member or "\\" in member or any(
                part.endswith((" ", ".")) or not part for part in member.rstrip("/").split("/")):
            raise ValueError("ambiguous project member path")
        if key.endswith((".gcode", ".gcode.md5", ".bgcode", ".gcode.3mf",
                         ".exe", ".ps1", ".bat", ".cmd", ".sh", ".py", ".dll")):
            raise ValueError("only unsliced projects without embedded scripts are supported")
        if (archive.getinfo(member).external_attr >> 16) & 0o170000 == 0o120000:
            raise ValueError("links in the project are not supported")
    for key in (SETTINGS, MODEL_SETTINGS, "3D/3dmodel.model"):
        if names.get(key.lower()) != key:
            raise ValueError("expected a saved Bambu Studio project with " + key)
    settings = strict_json(ProjectFiles._read(archive, SETTINGS))
    if not settings.get("printer_settings_id") or not settings.get("filament_settings_id"):
        raise ValueError("printer and material assignments required")
    for key, value in settings.items():
        if ("post_process" in key.casefold() or "postprocess" in key.casefold()) and value not in (
                None, "", [], [""]):
            raise ValueError("external post-processing is not allowed")
    for key, member in names.items():
        if key != MODEL_SETTINGS.lower() and not key.endswith(".rels"):
            continue
        data = ProjectFiles._read(archive, member)
        if b"<!" in data or b"\x00" in data:
            raise ValueError("unsupported XML declarations")
        document = ET.fromstring(data)
        for node in document.iter():
            if node.get("key", "").lower() in {"gcode_file", "post_process", "postprocess"} and (
                    node.get("value", "") or node.text):
                raise ValueError("linked G-code or post-processing present")
            target = node.get("Target", "")
            if (node.get("TargetMode", "").lower() == "external" or ":" in target
                    or target.startswith("//") or "\\" in target or ".." in target.split("/")):
                raise ValueError("external project relationship")
    return settings


def local_environment(folder):
    """Use empty per-run application data, temporary files and WebView state."""
    env = os.environ.copy()
    for key, part in (("APPDATA", "roaming"), ("LOCALAPPDATA", "local"), ("TEMP", "temp"),
                      ("WEBVIEW2_USER_DATA_FOLDER", "webview")):
        path = folder / part
        path.mkdir()
        env[key] = str(path)
    env["TMP"] = env["TEMP"]
    return env


def _execute(exe, work, source, index, profile, out):
    # All flags/filenames are constants. Only a bounded numeric plate is variable.
    args = [str(exe), "--datadir", str(profile), "--outputdir", str(out),
            "--slice", str(index), "--export-3mf", "slice.gcode.3mf", str(source)]
    startup = subprocess.STARTUPINFO()
    startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    startup.wShowWindow = subprocess.SW_HIDE
    helper = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL, cwd=work, env=local_environment(work),
                              startupinfo=startup, creationflags=subprocess.CREATE_NO_WINDOW, shell=False)
    try:
        return {"pid": helper.pid, "exit_code": helper.wait(timeout=CLI_TIMEOUT), "timeout": False}
    except subprocess.TimeoutExpired:
        # Only ever terminate this invocation's own CLI child.
        helper.kill()
        return {"pid": helper.pid, "exit_code": helper.wait(timeout=7), "timeout": True}


def _receipt(out, plate_index, version):
    receipt, sliced = out / "result.json", out / "slice.gcode.3mf"
    if not receipt.is_file() or receipt.is_symlink() or receipt.stat().st_size > MAX_RESULT:
        raise ValueError("new native result.json absent or invalid")
    result = strict_json(receipt.read_bytes())
    if type(result.get("return_code")) is not int or result["return_code"] != 0:
        raise ValueError("native result reports failure")
    rows = result.get("sliced_plates")
    if (type(result.get("plate_index")) is not int or result["plate_index"] != plate_index
            or not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], dict)
            or type(rows[0].get("id")) is not int or rows[0]["id"] != plate_index):
        raise ValueError("native result does not identify the requested plate")
    if not sliced.is_file() or sliced.is_symlink():
        raise ValueError("no new native G-code archive")
    parsed = inspect_slice(sliced, plate_index, 1)
    if len(parsed["plates"]) != 1 or parsed["issues"]:
        raise ValueError("unrecognized or ambiguous sliced toolpath")
    plate = parsed["plates"][0]
    if plate["index"] != plate_index or not plate["toolpath"] or plate["toolpath"]["layer_count"] < 1:
        raise ValueError("no matching toolpath with layers")
    if any(v is not True for v in plate["checks"].values()):
        raise ValueError("G-code checksum, layer count or maximum height is unconfirmed")
    with zipfile.ZipFile(sliced) as z:
        with z.open(plate["gcode_member"]) as stream:
            lead = stream.read(512)
        if not re.search(rb"(?m)^; BambuStudio " + re.escape(version.encode()) + rb"\s*$", lead):
            raise ValueError("native version not matched in generated G-code")
    return {"slice_path": str(sliced), "sha256": parsed["sha256"],
            "annotation_precision": plate.get("annotation_precision", {}),
            "plate_index": plate_index, "layer_count": plate["toolpath"]["layer_count"],
            "checks": plate["checks"], "issues": plate["issues"],
            "warnings": plate["warnings"][:20],
            "estimated_total_seconds": plate["estimated_total_seconds"],
            "estimated_weight_g": plate["estimated_weight_g"],
            "estimated_only": True, "materials_count": len(plate["materials"]),
            "filament_change_count": rows[0].get("filament_change_times"),
            "native_result": str(receipt), "native_return_code": result["return_code"]}


def _failure_record(out, index, exit_code):
    """Treat only this run's signed Studio code as a diagnosis, never as success."""
    file = out / "result.json"
    if file.is_symlink() or not file.is_file() or file.stat().st_size > MAX_RESULT:
        return {}
    try:
        result = strict_json(file.read_bytes())
    except (ValueError, OSError, RecursionError):
        return {}
    code = result.get("return_code")
    if (type(code) is not int or not -2147483648 <= code <= 2147483647 or not code
            or type(result.get("plate_index")) is not int or result["plate_index"] != index
            or (code & 0xffffffff) != (exit_code & 0xffffffff)):
        return {}
    info = {"native_result": str(file), "native_return_code": code, "status": "failed"}
    # 02.09.02.65, CLI_OBJECT_COLLISION_IN_SEQ_PRINT (tested on a two-cube plate).
    if code == -63:
        info["failure"] = "object_collision_in_sequential_print"
    # Also observed on an isolated by-layer, two-color plate with sparse
    # tower layers omitted. The code alone does not identify the objects.
    if code == -64 and str(result.get("error_string", "")).startswith("Object conflicts were detected."):
        info["failure"] = "object_conflicts_detected"
    return info


def native_slice(executable, output_root, source, expected_sha256, run_name, plate_index=1):
    """Run one local native slice. Preserve failed runs and never auto-retry."""
    if type(plate_index) is not int or not 1 <= plate_index <= 256:
        raise ValueError("select one plate, 1..256")
    exe, version = check_version(executable)
    path = ProjectFiles._source(source)
    if path.stat().st_size > 512 * 1024**2:
        raise ValueError("input exceeds 512 MiB")
    with path.open("rb") as stream:
        digest = ProjectFiles._hash_stream(stream)
        verify_digest(expected_sha256, digest)
        with zipfile.ZipFile(stream) as archive:
            check_project(archive)
        job = safe_run_dir(Path(output_root) / "native-slices", run_name)
        isolated = job / "input.3mf"
        stream.seek(0)
        with isolated.open("xb") as copy:
            shutil.copyfileobj(stream, copy, length=1024 * 1024)
    record = {"schema": 1, "status": "unverified", "job": str(job), "version": version,
              "source_sha256": digest, "plate_index": plate_index, "gui_input": False,
              "hardware_commands": 0, "physical_verified": False, "print_ready": False,
              "preview_verified": False, "auto_retry": False, "native_slice_verified": False}
    start = time.monotonic()
    try:
        verify_digest(digest, ProjectFiles._hash(isolated))
        out, profile, work = job / "out", job / "profile", job / "work"
        for folder in (out, profile, work):
            folder.mkdir()
        record.update(_execute(exe, work, isolated, plate_index, profile, out))
        if record["timeout"]:
            raise ValueError("local Studio CLI timed out")
        if record["exit_code"] != 0:
            record.update(_failure_record(out, plate_index, record["exit_code"]))
            if record.get("failure") == "object_collision_in_sequential_print":
                raise ValueError("逐件打印时对象净空冲突。请检查间距、打印顺序和机型的工具头净空。")
            if record.get("failure") == "object_conflicts_detected":
                raise ValueError("Studio 检测到对象冲突。请检查对象及擦料塔的布局与净空，具体冲突对象待核。")
            raise ValueError("local Studio CLI exited with an error")
        record.update(_receipt(out, plate_index, version))
        verify_digest(digest, ProjectFiles._hash(isolated))
        verify_digest(digest, ProjectFiles._hash(path))
        record.update(status="verified_with_warnings" if record["issues"] or record["warnings"] else "verified",
                      native_slice_verified=True)
    except (ValueError, OSError, ET.ParseError, zipfile.BadZipFile, subprocess.SubprocessError) as exc:
        record["reason"] = str(exc)[:400]
    finally:
        record["seconds"] = round(time.monotonic() - start, 3)
        with (job / "receipt.json").open("x", encoding="utf8") as handle:
            json.dump(record, handle, ensure_ascii=False, indent=2)
    return record
