"""3MF files are synthetic fixtures; no real user project is opened or modified."""
import hashlib
import json
from pathlib import Path
import zipfile
import pytest
from bambu_mcp.projects import ProjectFiles


@pytest.fixture
def projects(tmp_path):
    index = {"layer_height": {"definitions": [{"config_type": "coFloat"}]},
             "wall_loops": {"definitions": [{"config_type": "coInt"}]},
             "machine_start_gcode": {"definitions": [{"config_type": "coString"}]}}
    return ProjectFiles(tmp_path / "variants", index)


def make_project(path, sliced=False, bad_path=False):
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml", "<Types/>")
        z.writestr("Metadata/project_settings.config", json.dumps({
            "printer_model": "Bambu Lab P2S", "layer_height": "0.2", "wall_loops": "2",
            "machine_start_gcode": "G28"}))
        z.writestr("Metadata/model_settings.config", '<config><object id="1"><metadata key="wall_loops" value="4"/></object></config>')
        z.writestr("3D/3dmodel.model", b"original mesh bytes")
        if sliced: z.writestr("Metadata/plate_1.gcode", "G1 X1")
        if bad_path: z.writestr("../escape.txt", "never extract")
    return path


def test_inspection_reports_saved_values_and_local_overrides(projects, tmp_path):
    source = make_project(tmp_path / "model.3mf")
    result = projects.inspect(source, ["layer_height", "wall_loops"])
    assert result["settings"] == {"layer_height": "0.2", "wall_loops": "2"}
    assert result["object_overrides"][0]["key"] == "wall_loops"
    assert result["evidence"] == "saved_project_not_unsaved_live_state"


def test_variant_changes_only_requested_config_and_preserves_source_and_mesh(projects, tmp_path):
    source = make_project(tmp_path / "model.3mf")
    before = hashlib.sha256(source.read_bytes()).hexdigest()
    result = projects.variant(source, "test.3mf", {"layer_height": "0.12"})
    output = Path(result["path"])
    assert output.parent == projects.output_root
    assert hashlib.sha256(source.read_bytes()).hexdigest() == before
    with zipfile.ZipFile(output) as z:
        data = json.loads(z.read("Metadata/project_settings.config"))
        assert data["layer_height"] == "0.12"
        assert data["wall_loops"] == "2"
        assert z.read("3D/3dmodel.model") == b"original mesh bytes"
    assert result["native_acceptance"] is False


def test_variant_never_overwrites_an_existing_file(projects, tmp_path):
    source = make_project(tmp_path / "model.3mf")
    projects.variant(source, "test.3mf", {"layer_height": "0.12"})
    before = (projects.output_root / "test.3mf").read_bytes()
    with pytest.raises(ValueError, match="exist"):
        projects.variant(source, "test.3mf", {"layer_height": "0.3"})
    assert (projects.output_root / "test.3mf").read_bytes() == before


@pytest.mark.parametrize("name", ["../escape.3mf", "C:/escape.3mf", "same.gcode", "CON.3mf", "file:stream.3mf"])
def test_variant_filename_cannot_escape_output_root(projects, tmp_path, name):
    source = make_project(tmp_path / "model.3mf")
    with pytest.raises(ValueError):
        projects.variant(source, name, {"layer_height": "0.12"})


def test_sliced_sources_cannot_create_mismatched_parameters_and_gcode(projects, tmp_path):
    source = make_project(tmp_path / "sliced.3mf", sliced=True)
    assert projects.inspect(source)["contains_sliced_toolpath"]
    with pytest.raises(ValueError, match="sliced"):
        projects.variant(source, "new.3mf", {"layer_height": "0.12"})
    assert not (projects.output_root / "new.3mf").exists()


@pytest.mark.parametrize("patch", [{"unknown": "2"}, {"machine_start_gcode": "G1 X100"}, {"wall_loops": {"oops": 1}}])
def test_variant_rejects_unknown_keys_gcode_and_wrong_json_shape(projects, tmp_path, patch):
    source = make_project(tmp_path / "model.3mf")
    with pytest.raises(ValueError):
        projects.variant(source, "new.3mf", patch)


def test_unsafe_archive_members_are_rejected_without_extraction(projects, tmp_path):
    source = make_project(tmp_path / "bad.3mf", bad_path=True)
    with pytest.raises(ValueError, match="member"):
        projects.variant(source, "new.3mf", {"layer_height": "0.12"})
    assert not (tmp_path / "escape.txt").exists()


def test_linked_output_root_cannot_redirect_writes_outside_project(tmp_path):
    import _winapi
    outside = tmp_path / "outside"
    outside.mkdir()
    link = tmp_path / "variants"
    _winapi.CreateJunction(str(outside), str(link))
    source = make_project(tmp_path / "model.3mf")
    index = {"layer_height": {"definitions": [{"config_type": "coFloat"}]}}
    linked = ProjectFiles(link, index)
    with pytest.raises(ValueError, match="link"):
        linked.variant(source, "new.3mf", {"layer_height": "0.1"})
    assert not (outside / "new.3mf").exists()


@pytest.mark.parametrize("value", ["nan", "inf", "banana", "1.5"])
def test_integer_parameters_require_finite_whole_numbers(projects, tmp_path, value):
    source = make_project(tmp_path / "model.3mf")
    with pytest.raises(ValueError):
        projects.variant(source, "invalid.3mf", {"wall_loops": value})
    assert not (projects.output_root / "invalid.3mf").exists()
