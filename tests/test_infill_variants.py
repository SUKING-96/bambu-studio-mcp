import hashlib
import json
from pathlib import Path
import zipfile
import pytest

from bambu_mcp.infill import create_infill_variant, infill_plan, table
from bambu_mcp.projects import layer_comparison, ProjectFiles
from bambu_mcp.routes import SourceRoutes

FIELDS = {"sparse_infill_pattern": "lockedzag", "sparse_infill_density": "18%",
          "skin_infill_density": "16%", "skeleton_infill_density": "23%",
          "sparse_infill_line_width": "0.48", "skin_infill_line_width": "0.43",
          "skeleton_infill_line_width": "0.47", "locked_skin_infill_pattern": "crosszag",
          "locked_skeleton_infill_pattern": "zigzag", "infill_lock_depth": "1", "skin_infill_depth": "2"}
BOTH = {"sparse_infill_density": "21%", "skeleton_infill_density": "29%",
        "sparse_infill_line_width": "0.46", "skeleton_infill_line_width": "0.49"}


def fixture(folder, version="02.09.02.65", extra=None):
    p = folder / "C1.3mf"
    settings = {**FIELDS, "print_settings_id": "0.20mm Standard @BBL P2S", "layer_height": "0.16",
                "printer_settings_id": "P2S", "filament_settings_id": ["PLA"], "filament_colour": ["#FFFFFF"],
                "different_settings_to_system": ["layer_height", "", ""], **(extra or {})}
    with zipfile.ZipFile(p, "x") as z:
        z.writestr("Metadata/project_settings.config", json.dumps(settings))
        z.writestr("Metadata/model_settings.config", '<config><object id="2"><part id="1" subtype="normal_part"/>'
                   '<part id="4" subtype="modifier_part"/></object></config>')
        z.writestr("3D/3dmodel.model", '<model><metadata name="Application">BambuStudio-' + version +
                   '</metadata></model>')
    return p


@pytest.mark.parametrize("scope,obj,part", [("global",None,None), ("object","2",None),
                                           ("part","2","1"), ("modifier","2","4")])
def test_parent_first_explicit_children_last_and_no_mutation_of_original(tmp_path, scope, obj, part):
    p = fixture(tmp_path)
    original = p.read_bytes()
    args = dict(scope=scope, object_id=obj, part_id=part, policy="studio")
    plan = infill_plan(tmp_path, p, dict(reversed(list(BOTH.items()))), **args)
    expected = {**BOTH, "skin_infill_density": "21%", "skin_infill_line_width": "0.46"}
    assert plan["writes"] == expected and plan["after"] == {**FIELDS, **expected}
    assert len(plan["propagation"]) == 4 and plan["locked_zag_with_fill"]
    file = create_infill_variant(tmp_path, p, BOTH, "copy.3mf", plan["plan_sha256"], **args)
    assert file["saved_values_verified"] and not file["native_acceptance"]
    assert p.read_bytes() == original
    assert file["source_sha256"] == hashlib.sha256(original).hexdigest()
    assert file["origins"]["skeleton_infill_density"]["scope"] == ("part" if part else scope)
    with zipfile.ZipFile(file["path"]) as z:
        dirty = json.loads(z.read("Metadata/project_settings.config"))["different_settings_to_system"]
        assert dirty[1:] == ["", ""]
        assert set(dirty[0].split(";")) == {"layer_height"} | (set(expected) if obj is None else set())
    with pytest.raises(ValueError, match="exists"):
        create_infill_variant(tmp_path, p, BOTH, "copy.3mf", plan["plan_sha256"], **args)


def test_keep_different_children_default_and_propagate_only_matching(tmp_path):
    p = fixture(tmp_path, extra={"skin_infill_density": "18.00%"})
    plan = infill_plan(tmp_path, p, {"sparse_infill_density":"24%"})
    assert plan["writes"] == {"sparse_infill_density":"24%", "skin_infill_density":"24%"}
    assert plan["after"]["skeleton_infill_density"] == "23%"
    assert [e["action"] for e in plan["propagation"]] == ["keep_different_child", "follow_parent"]


def test_preview_digest_includes_policy_scope_source_and_final_values(tmp_path):
    p = fixture(tmp_path)
    plan = infill_plan(tmp_path, p, BOTH)
    for update, args in [(BOTH, {"policy":"studio"}), (BOTH, {"object_id":"2", "scope":"object"}),
                         ({**BOTH, "skin_infill_density": "26%"}, {})]:
        with pytest.raises(ValueError, match="SHA-256"):
            create_infill_variant(tmp_path, p, update, "copy.3mf", plan["plan_sha256"], **args)
    with zipfile.ZipFile(p, "a") as z:
        z.writestr("Metadata/note.txt", "changed")
    with pytest.raises(ValueError, match="SHA-256"):
        create_infill_variant(tmp_path, p, BOTH, "copy.3mf", plan["plan_sha256"])
    with pytest.raises(ValueError, match="after preview"):
        table(tmp_path).variant(p, "wrong.3mf", BOTH, expected_sha256=plan["source_sha256"])
    assert not (tmp_path / "copy.3mf").exists() and not (tmp_path / "wrong.3mf").exists()


@pytest.mark.parametrize("update", [{}, {"skeleton_infill_density": "101%"}, {"skin_infill_density": "9"},
        {"sparse_infill_density":"18.00%"}, {"infill_lock_depth":"nan"}, {"sparse_infill_line_width":"0.4%"},
        {"sparse_infill_density": 1}, {"gcode":"X"}, {"sparse_infill_pattern":"locked_zag"}])
def test_no_invented_keys_values_or_noop(tmp_path, update):
    with pytest.raises(ValueError):
        infill_plan(tmp_path, fixture(tmp_path), update)


def test_unsupported_versions_scripts_and_scope(tmp_path):
    with pytest.raises(ValueError, match="Studio"):
        infill_plan(tmp_path, fixture(tmp_path, "02.08.04.57"), BOTH)
    for i, extra in enumerate([{"post_process":"x"}, {"skeleton_infill_density":None}]):
        d = tmp_path / str(i)
        d.mkdir()
        with pytest.raises(ValueError):
            infill_plan(tmp_path, fixture(d, extra=extra), BOTH)
    with pytest.raises(ValueError):
        SourceRoutes(version="02.09.02.66")


def test_routes_29_include_nozzle_scaled_width_and_separate_older_release(tmp_path):
    routes = SourceRoutes(version="02.09.02.65")
    width = routes.parameter("sparse_infill_line_width")
    assert width["routes"][0]["construction"] == "append_nozzle_scaled_option"
    assert width["routes"][0]["line"] == 3118
    assert "modifier" in width["scopes"] and "height_range" in width["scopes"]
    assert routes.parameter("skeleton_infill_density")["routes"][0]["page"] == "Strength"
    assert SourceRoutes().data["target_version"] == "02.08.04.57"
    p = fixture(tmp_path)
    files = ProjectFiles(tmp_path, {})
    for result in [files.inspect(p), files.effective(p)]:
        item = result["layer_height_comparison"]
        assert item["differs_from_name"] and item["saved_mm"] == .16 and item["nominal_mm_from_name"] == .2
    assert layer_comparison({"print_settings_id":"my profile","layer_height":"0.2"}) is None
    assert layer_comparison({"print_settings_id":"0.2 mm Other","layer_height":"NaN"}) is None
