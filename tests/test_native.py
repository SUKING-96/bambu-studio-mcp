import hashlib
import json
from pathlib import Path
import subprocess
from zipfile import ZipFile

import pytest

from bambu_mcp import native


VER = "02.09.02.65"


@pytest.fixture
def ready(tmp_path, monkeypatch):
    project = tmp_path / "test.3mf"
    with ZipFile(project, "w") as z:
        z.writestr("3D/3dmodel.model", "<model/>")
        z.writestr("Metadata/project_settings.config",
                   json.dumps({"printer_settings_id": "probe", "filament_settings_id": ["probe"]}))
        z.writestr("Metadata/model_settings.config", "<config/>")
    digest = hashlib.sha256(project.read_bytes()).hexdigest()
    monkeypatch.setattr(native, "check_version", lambda x: (Path("bambu-studio.exe"), VER))
    return dict(source=project, expected_sha256=digest, executable="fake", run_name="case01",
                output_root=tmp_path / "out")


def wire_job(monkeypatch, *, wrong=None):
    launches = []

    def run(exe, work, src, plate, profile, out):
        launches.append((work, src, profile, out))
        assert len({p.parent for p in (work, src, profile, out)}) == 1
        assert src.name == "input.3mf" and src.is_file()
        assert all(not list(p.iterdir()) for p in (work, out, profile))
        if wrong == "missing":
            return dict(pid=11, timeout=False, exit_code=0)
        obj = {"return_code": 0, "plate_index": 1, "sliced_plates": [{"id": 1}]}
        if wrong == "return_code":
            obj["return_code"] = 3
        if wrong == "boolean":
            obj["return_code"] = False
        if wrong == "plate_mismatch":
            obj["plate_index"] = 2
        if wrong == "two":
            obj["sliced_plates"].append({"id": 2})
        (out / "result.json").write_text(json.dumps(obj))
        if wrong != "absent":
            with ZipFile(out / "slice.gcode.3mf", "w") as z:
                version = "00.00.00.00" if wrong == "version" else VER
                z.writestr("Metadata/plate_1.gcode", f"; BambuStudio {version}\n; header\n")
        if wrong == "changed_copy":
            src.write_bytes(b"changed")
        return {"pid": 11, "timeout": wrong == "timeout", "exit_code": 1 if wrong == "exit" else 0}

    def read(path, index, limit):
        return {"issues": [], "plates": [{"index": index, "toolpath": {"layer_count": 125}, "issues": [],
            "checks": {"md5_matches": None if wrong == "md5" else True, "declared_layer_count_matches": True,
                       "z_matches_header": wrong != "height"}, "estimated_total_seconds": 3, "estimated_weight_g": 1,
            "materials": [], "warnings": [], "gcode_member": "Metadata/plate_1.gcode"}], "sha256": "b" * 64}

    monkeypatch.setattr(native, "_execute", run)
    monkeypatch.setattr(native, "inspect_slice", read)
    return launches


def test_one_new_job_retains_input_and_declares_no_print_permission(ready, monkeypatch):
    launches = wire_job(monkeypatch)
    saved = native.native_slice(**ready)
    assert saved["native_slice_verified"] and saved["layer_count"] == 125
    assert saved["print_ready"] is False and saved["preview_verified"] is False
    assert saved["gui_input"] is False and saved["hardware_commands"] == 0
    assert ready["source"].read_bytes() == launches[0][1].read_bytes()
    assert json.loads((Path(saved["job"]) / "receipt.json").read_bytes()) == saved
    with pytest.raises(ValueError, match="already exists"):
        native.native_slice(**ready)
    assert len(launches) == 1


@pytest.mark.parametrize("wrong", ["missing", "return_code", "boolean", "plate_mismatch", "two", "absent", "exit",
                                   "timeout", "version", "md5", "height", "changed_copy"])
def test_no_positive_receipt_from_exit_code_or_stale_metadata(ready, monkeypatch, wrong):
    launches = wire_job(monkeypatch, wrong=wrong)
    result = native.native_slice(**ready)
    assert result["status"] == "unverified" and not result["native_slice_verified"]
    assert "reason" in result and result["auto_retry"] is False
    assert len(launches) == 1
    assert hashlib.sha256(ready["source"].read_bytes()).hexdigest() == ready["expected_sha256"]


@pytest.mark.parametrize("values", [{"run_name": "a/b"}, {"run_name": "CON"}, {"run_name": "--test"},
                                    {"run_name": ""}, {"run_name": "x" * 61}, {"plate_index": True},
                                    {"plate_index": 0}, {"plate_index": 257}, {"expected_sha256": "b" * 64}])
def test_refuses_unsafe_job_before_launch(ready, monkeypatch, values):
    launches = wire_job(monkeypatch)
    with pytest.raises(ValueError):
        native.native_slice(**{**ready, **values})
    assert not launches


def test_cli_flags_are_fixed_and_executable_not_supplied_by_project(tmp_path, monkeypatch):
    if not hasattr(subprocess, "STARTUPINFO"):
        pytest.skip("Windows process startup ABI")
    invocations = []
    class P:
        pid = 902
        def wait(self, timeout=None):
            return 0
    def fake(argv, **kwargs):
        invocations.append((argv, kwargs))
        return P()
    monkeypatch.setattr(native.subprocess, "Popen", fake)
    folders = [tmp_path / s for s in ("work", "profile", "out")]
    for path in folders:
        path.mkdir()
    work, profile, out = folders
    native._execute("bambu-studio.exe", work, tmp_path / "input.3mf", 2, profile, out)
    (argv, kw), = invocations
    assert argv == ["bambu-studio.exe", "--datadir", str(profile), "--outputdir", str(out), "--slice", "2",
                    "--export-3mf", "slice.gcode.3mf", str(tmp_path / "input.3mf")]
    assert kw["cwd"] == work and not kw["shell"] and kw["creationflags"] == subprocess.CREATE_NO_WINDOW
    assert all(Path(kw["env"][key]).parent == work for key in ("APPDATA", "LOCALAPPDATA", "TEMP", "TMP"))
