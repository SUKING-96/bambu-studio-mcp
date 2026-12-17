"""Workflow guards and readback. No Studio launch in the unit suite."""
from pathlib import Path
import ast
import json
import pytest

from bambu_mcp import studio_lab as lab
from bambu_mcp import _studio_worker as worker

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "projects/studio-labs"


def test_fixture_content_is_pinned(tmp_path):
    with pytest.raises(ValueError, match="C1"):
        lab.check_fixture(tmp_path)
    (tmp_path / lab.FIXTURE_NAME).write_bytes(b"\1" * 5557)
    with pytest.raises(ValueError, match="SHA-256"):
        lab.check_fixture(tmp_path)
    new = tmp_path / "new"
    new.mkdir()
    lab.write_cube(new / lab.FIXTURE_NAME)
    original, data = lab.check_fixture(new)
    assert data == original.read_bytes()


@pytest.mark.parametrize("name",["arbitrary", "", "send", "control", "Support", None])
def test_never_expose_an_arbitrary_job(tmp_path, name):
    with pytest.raises(ValueError, match="unknown"):
        lab.run_studio_lab(None, tmp_path, "clean", name)
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("case,label", [("support","r2_support_03"), ("clone","r2_clone_01"), ("paint","r2_paint_01"),
                                         ("variable_height", "../../artifacts/native-20261213-r2/gui-f")])
def test_reinspect_stored_lab_outputs(case,label):
    path = DATA / label / ("012-variable.3mf" if case=="variable_height" else "C1.3mf")
    if not path.is_file():
        pytest.skip("recorded private desktop samples are separate from the release package")
    r = lab.check_result(path, case)
    assert r["instance_count"] == (2 if case == "clone" else 1)
    assert r["verified_brush_face"] == (4 if case == "paint" else None)
    assert r["enable_support"] == ("1" if case == "support" else "0")
    assert r["geometry_sha256"] == lab.GEOMETRY_SHA
    if case=="variable_height":
        assert r["height_profile"]["minimum_mm"] == .155
    else:
        assert r["height_profile"] is None
    for other in set(lab.SCENARIOS) - {case}:
        with pytest.raises(ValueError):
            lab.check_result(path, other)


def test_worker_uses_targeted_messages_only_and_private_desktop():
    src = Path(worker.__file__).read_text(encoding="utf8")
    code = ast.parse(src)
    names = {node.attr for node in ast.walk(code) if isinstance(node, ast.Attribute)}
    assert not {"SetCursorPos","SendInput","mouse_event","keybd_event","SetForegroundWindow",
                "SwitchDesktop","AttachThreadInput","ShellExecute","DESKTOP_SWITCHDESKTOP"} & names
    assert {"SetThreadDesktop","CreateDesktop","CreateProcess","PostMessage","AssignProcessToJobObject",
            "ResumeThread","IsProcessInJob","OpenInputDesktop","EnumDesktopWindows"} <= names
    assert not any(isinstance(n, ast.Assert) for n in ast.walk(code))


def test_color_slot_badge_alone_is_not_material_readiness():
    exp=worker.Experiment.__new__(worker.Experiment)
    exp.main=1
    rows=[(5,"Button","2",341,562,30,30,True,1)]
    exp.nodes=lambda h:rows
    assert not exp.two_materials_ready()
    rows.extend([(6,"wxWindow"," PLA Basic",65,555,204,45,True,1),
                 (7,"wxWindow"," PLA Basic",380,555,204,45,True,1)])
    assert not exp.two_materials_ready()
    rows.append((8,"wxDataView","wxdataviewctrlmainwindow",12,784,628,419,True,1))
    assert exp.two_materials_ready()
    rows[2]=(7,"wxWindow"," PLA Basic",380,555,204,45,False,1)
    assert not exp.two_materials_ready()


def test_partial_paint_must_still_fail_saved_inspection():
    path=DATA/"r2_ea9c76e167_paint/C1.3mf"
    if not path.exists():
        pytest.skip("development-only interrupted color fixture")
    with pytest.raises(ValueError,match="paint_color"):
        lab.check_result(path,"paint")


def test_repaired_material_initialization_and_fresh_height_worker_outputs():
    for label,case in [("r2_paint_02","paint"),("r2_height_07","variable_height")]:
        directory=DATA/label
        if not (directory/"receipt.json").exists():
            pytest.skip("development-only private Studio results")
        receipt=json.loads((directory/"receipt.json").read_bytes())
        current=lab.check_result(directory/"C1.3mf",case)
        assert receipt["original_unchanged"] and receipt["native_gui_verified"] and receipt["native_slice_verified"]
        assert receipt["worker"]["normal_exit"] and not receipt["worker"]["input_desktop_used"]
        assert receipt["project_sha256"]==current["project_sha256"]
        if case=="paint":
            events=[json.loads(row) for row in (directory/"events.jsonl").read_text("utf8").splitlines()]
            steps=[event["event"] for event in events]
            assert steps.index("verified_material_rows")<steps.index("brush_attempt")
            assert set(current["annotated_faces"].values())=={1}
        else:
            assert current["height_profile"]["minimum_mm"]==.155
            assert receipt["minimum_sliced_layer_mm"]==pytest.approx(.155047)


def test_no_forged_success_if_worker_fails_or_did_not_exit(tmp_path, monkeypatch):
    monkeypatch.setattr(lab,"check_version",lambda exe: (exe,"02.09.02.65"))
    monkeypatch.setattr(lab,"check_fixture",lambda root: (Path("unused"),b"copy"))
    def fake(executable,job,scenario):
        (job/"worker.json").write_text(json.dumps({"scenario":"paint","normal_exit":False}),encoding="utf8")
    monkeypatch.setattr(lab,"_run_worker",fake)
    value=lab.run_studio_lab("unused",tmp_path,"invalid-receipt","paint")
    assert not value["native_gui_verified"] and not value["native_slice_verified"]
    assert value["status"] == "unverified" and "receipt" in value["reason"]
    assert Path(value["job"],"receipt.json").exists()
    with pytest.raises(ValueError,match="already exists"):
        lab.run_studio_lab("unused",tmp_path,"invalid-receipt","paint")


def test_lab_worker_config_is_separate_and_never_replaces_a_profile(tmp_path):
    folder=tmp_path/"isolated"
    worker.config(folder,"02.09.02.65")
    profile=json.loads((folder/"BambuStudio.conf").read_text(encoding="utf8"))
    assert profile["app"]["single_instance"] is False
    assert profile["app"]["sync_user_preset"] is False
    assert profile["app"]["installed_networking"]=="0"
    assert profile["app"]["user_mode"]=="advanced"
    with pytest.raises(FileExistsError):
        worker.config(folder,"02.09.02.65")


@pytest.mark.parametrize("bad", [
    b"object_id=2|0;0.2;1;0.16;10;0.15;14;0.16;20;0.16",
    b"object_id=1|0;0.2;1;0.16;10;nan;14;0.16;20;0.16",
    b"object_id=1|0;0.2;1;0.16;2;0.15;14;0.16;20;0.16",
    b"object_id=1|0;0.2;1;0.16;10;0.16;14;0.16;20;0.16",
    b"object_id=1|0;0.2;1;0.16;10;0.15;9;0.16;20;0.16",
])
def test_height_curve_has_to_be_local_on_the_correct_object(tmp_path,bad):
    import zipfile
    with zipfile.ZipFile(tmp_path/"profile.3mf","x") as archive:
        archive.writestr(lab.PROFILE,bad)
    with zipfile.ZipFile(tmp_path/"profile.3mf") as archive:
        with pytest.raises(ValueError):
            lab._height_profile(archive,"variable_height")
        with pytest.raises(ValueError):
            lab._height_profile(archive,"clone")
