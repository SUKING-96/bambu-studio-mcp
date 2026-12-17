"""Repeatable native smoke tests. The caller cannot select a file, window or device."""
from __future__ import annotations

import json
import math
import hashlib
from pathlib import Path
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
import zipfile

from .native import check_version, safe_run_dir, verify_digest, native_slice, strict_json
from .paint import inspect_paint, CHANNELS
from .example import write_cube
from .projects import ProjectFiles, SETTINGS, MODEL_SETTINGS

FIXTURE_NAME = "synthetic-cube.3mf"
FIXTURE_SHA = "2e82d301896ad517855d4e27c137bee67b1efd4ea131b91f6579fb8f60918f51"
SCENARIOS = ("paint", "clone", "support", "variable_height")
PROFILE = "Metadata/layer_heights_profile.txt"
WORKER_TIMEOUT = 270
GEOMETRY_SHA = "ca7a965fcfee3bcb2cd932d9a4ddd505f91a74a1b838c7a5e7e943d9fc34f9a4"


def check_fixture(projects):
    path = Path(projects).absolute() / FIXTURE_NAME
    if path.is_symlink() or not path.is_file() or path.stat().st_size != 5557:
        raise ValueError("requires the bundled C1 cube")
    data = path.read_bytes()
    verify_digest(FIXTURE_SHA, hashlib.sha256(data).hexdigest())
    return path, data


def _height_profile(archive, scenario):
    present = PROFILE in archive.namelist()
    if (scenario == "variable_height") != present:
        raise ValueError("missing or unexpected variable-height control points")
    if not present:
        return None
    data = ProjectFiles._read(archive, PROFILE)
    if len(data) > 4000 or not data.startswith(b"object_id=1|"):
        raise ValueError("unexpected height profile scope or size")
    entries = [float(v) for v in data[12:].strip().split(b";")]
    if not 10 <= len(entries) <= 200 or len(entries) % 2 or not all(math.isfinite(n) for n in entries):
        raise ValueError("invalid height profile points")
    z, h = entries[::2], entries[1::2]
    if (z[0] != 0 or z[-1] != 20 or h[0] != .2 or h[-1] != .16
            or any(a>b for a,b in zip(z,z[1:])) or max(h) > .2 or not .125 <= min(h) < .16
            or not 8.5 < z[h.index(min(h))] < 11.5
            or any((height < .16 and not 7.5 < position < 12.5) for position,height in zip(z,h))):
        raise ValueError("unexpected local change in variable layer height")
    return {"control_points":len(z), "minimum_mm":min(h), "minimum_at_z_mm":z[h.index(min(h))],
            "sha256":hashlib.sha256(data).hexdigest()}


def check_result(path, scenario):
    """Require evidence from the saved project independently of worker event logs."""
    if scenario not in SCENARIOS:
        raise ValueError("unknown studio lab scenario")
    with zipfile.ZipFile(path) as z:
        profile = _height_profile(z, scenario)
        settings = strict_json(ProjectFiles._read(z, SETTINGS))
        model = ET.fromstring(ProjectFiles._read(z, "3D/3dmodel.model"))
        build = model.findall("{*}build/{*}item")
        meta = ET.fromstring(ProjectFiles._read(z, MODEL_SETTINGS))
        instances = meta.findall("plate/model_instance")
        if (settings.get("printer_settings_id") != "Bambu Lab A1 0.4 nozzle"
                or settings.get("nozzle_diameter") != ["0.4"]
                or settings.get("curr_bed_type") != "Textured PEI Plate"
                or settings.get("layer_height") != "0.16"
                or len(meta.findall("plate")) != 1
                or any(item.get("printable") != "1" for item in build)):
            raise ValueError("unexpected fixture settings")
        if len(build) != (2 if scenario == "clone" else 1) or len(instances) != len(build):
            raise ValueError("build and plate instance counts do not match the scenario")
        if len({item.get("transform") for item in build}) != len(build):
            raise ValueError("duplicate build placement")
        if settings.get("enable_support") != ("1" if scenario == "support" else "0"):
            raise ValueError("unexpected saved support state")
        slots = settings.get("filament_settings_id")
        if slots != ["Bambu PLA Basic @BBL A1"] * (2 if scenario == "paint" else 1):
            raise ValueError("unexpected material assignment")
    ink = inspect_paint(path)
    if len(ink["meshes"]) != 1 or ink["meshes"][0]["geometry_sha256"] != GEOMETRY_SHA:
        raise ValueError("fixture geometry changed")
    if scenario == "paint":
        for channel in CHANNELS:
            paint = ink["meshes"][0]["channels"][channel]
            expected = 2 if channel == "paint_color" else 1
            if (paint["indices"] != [4] or paint["split_faces"] != 1 or
                    set(paint["leaf_states"]) != {0, expected}):
                raise ValueError("a native paint brush, selected face or material did not match " + channel)
    elif any(ink["annotated_faces"].values()):
        raise ValueError("unexpected mesh painting")
    return {"project_sha256": ink["sha256"], "project_path": str(path),
            "instance_count": len(build), "annotated_faces": ink["annotated_faces"],
            "geometry_sha256": GEOMETRY_SHA, "verified_brush_face": 4 if scenario == "paint" else None,
            "material_count": len(slots), "enable_support": settings["enable_support"],
            "height_profile":profile, "saved_values_verified": True}


def _run_worker(executable, job, scenario):
    script = Path(__file__).with_name("_studio_worker.py")
    flags = subprocess.CREATE_NO_WINDOW
    # Isolated Python has no cwd or PYTHONPATH imports. The worker imports only this package.
    args = [sys.executable, "-I", "-X", "utf8", str(script), str(job), str(executable), scenario]
    with (job / "worker.log").open("xb") as log:
        result = subprocess.run(args, cwd=job, creationflags=flags, stdin=subprocess.DEVNULL,
                                stdout=log, stderr=subprocess.STDOUT, timeout=WORKER_TIMEOUT)
    if result.returncode != 0:
        raise ValueError("private Studio workflow did not finish; inspect this run's worker.log and events.jsonl")


def run_studio_lab(executable, projects, run_name, scenario):
    """Exercise an unmodified C1 fixture, always on its own non-input desktop."""
    if scenario not in SCENARIOS:
        raise ValueError("unknown studio lab scenario")
    exe, version = check_version(executable)
    job = safe_run_dir(Path(projects) / "studio-labs", run_name)
    write_cube(job / FIXTURE_NAME)
    original, data = check_fixture(job)
    project = job / "C1.3mf"
    with project.open("xb") as dest:
        dest.write(data)
    started = time.monotonic()
    receipt = {"schema": 1, "status": "unverified", "job": str(job), "scenario": scenario,
               "source_sha256": FIXTURE_SHA, "version": version, "shared_input_events": 0,
               "hardware_commands": 0, "physical_verified": False, "print_ready": False,
               "auto_retry": False, "native_gui_verified": False, "native_slice_verified": False}
    try:
        _run_worker(exe, job, scenario)
        summary = strict_json((job / "worker.json").read_bytes())
        if (summary.get("scenario") != scenario or summary.get("normal_exit") is not True
                or summary.get("private_desktop") is not True or summary.get("input_desktop_used") is not False
                or summary.get("project_sha256") != ProjectFiles._hash(project)):
            raise ValueError("incomplete private desktop receipt")
        receipt["worker"] = summary
        receipt.update(check_result(project, scenario))
        receipt["native_gui_verified"] = True
        checked = native_slice(exe, job, project, receipt["project_sha256"], "reload")
        receipt["native"] = checked
        if not checked["native_slice_verified"]:
            raise ValueError("native re-slice did not produce a verified archive")
        if inspect_paint(checked["slice_path"])["meshes"] != inspect_paint(project)["meshes"]:
            raise ValueError("mesh painting or geometry changed after reload")
        with zipfile.ZipFile(checked["slice_path"]) as z:
            if _height_profile(z, scenario) != receipt["height_profile"]:
                raise ValueError("variable-height points changed after reload")
        if scenario == "variable_height":
            from .slices import inspect_slice
            result = inspect_slice(checked["slice_path"], 1, 1)["plates"][0]["toolpath"]
            if not (0.12 < result["min_layer_height_mm"] < .16 and result["height_annotation_mismatches"] == 0):
                raise ValueError("variable-height change not confirmed in sliced layers")
            receipt["minimum_sliced_layer_mm"] = result["min_layer_height_mm"]
        verify_digest(FIXTURE_SHA, ProjectFiles._hash(original))
        receipt.update(native_slice_verified=True, reload_preserved_mesh=True,
                       original_unchanged=True, status=checked["status"])
    except (ValueError, OSError, KeyError, ET.ParseError, zipfile.BadZipFile, subprocess.SubprocessError) as exc:
        receipt["reason"] = str(exc)[:400]
    finally:
        receipt["seconds"] = round(time.monotonic() - started, 3)
        with (job / "receipt.json").open("x", encoding="utf8") as f:
            json.dump(receipt, f, ensure_ascii=False, indent=2)
    return receipt
