import hashlib
import json
from pathlib import Path
from zipfile import ZipFile

import pytest
from bambu_mcp.paint import (CHANNELS, CORE, MAIN, PRODUCTION, decode_states,
                              encode_state, inspect_paint, paint_faces)
from bambu_mcp.native import check_project


MEMBER = "3D/Objects/object_1.model"


def cube(path, *, shared=False, original="", result=None):
    header = f'<model xmlns="{CORE[1:-1]}" xmlns:p="{PRODUCTION[1:-1]}">'
    mesh = (header + '<resources><object id="1"><mesh><vertices>'
            '<vertex x="0" y="0" z="0"/><vertex x="1" y="0" z="0"/><vertex x="0" y="1" z="0"/>'
            f'</vertices><triangles><triangle v1="0" v2="1" v3="2"{original}/>'
            '<triangle v1="2" v2="1" v3="0" /></triangles></mesh></object></resources></model>')
    ref = f'<object id="2"><components><component p:path="/{MEMBER}" objectid="1"/></components></object>'
    main = header + "<resources>" + ref + (ref.replace('id="2"', 'id="3"') if shared else "")
    main += '</resources><build><item objectid="2"/></build></model>'
    config = {"post_process": [], "printer_settings_id": "fixture",
              "filament_settings_id": ["PLA A", "PLA B", "PLA C"]}
    with ZipFile(path, "x") as z:
        for name, data in {MAIN: main, MEMBER: mesh, "Metadata/project_settings.config": json.dumps(config),
                           "Metadata/model_settings.config": "<config/>", **(result or {})}.items():
            z.writestr(name, data)
    return path


def write(path, **kwargs):
    args = dict(output_root=path.parent / "out", source=path,
                expected_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                name="p.3mf", member=MEMBER, mesh_id="1", faces=[0],
                channel="paint_color", state=2)
    return paint_faces(**{**args, **kwargs})


@pytest.mark.parametrize("state", [1, 2, 3, 4, 17, 18, 19, 32, 33, 97, 127])
def test_whole_face_state_encoding(state):
    assert decode_states(encode_state(state)) == {state: 1}
    assert tuple(encode_state(i) for i in (1, 2, 3, 17, 18)) == ("4", "8", "0C", "EC", "0FC")


@pytest.mark.parametrize("code", ["", "f", "C", "1", "FF", "41", "010000", "C4", "FFFFC", "4" * 16, "\n", None])
def test_incomplete_or_extra_data_is_not_paint(code):
    with pytest.raises(ValueError):
        decode_states(code)


def test_split_faces_count_leaves_not_surface_area():
    assert decode_states("84003") == {1: 1, 2: 1, 0: 2}
    assert decode_states("841") == {1: 1, 2: 1}
    assert decode_states("0008413") == {1: 1, 2: 1, 0: 3}
    with pytest.raises(ValueError, match="extra data"):
        decode_states("00008413")


@pytest.mark.parametrize("key", CHANNELS)
def test_copy_keeps_geometry_sidecars_and_other_channels(tmp_path, key):
    other = "paint_color" if key != "paint_color" else "paint_supports"
    src = cube(tmp_path / "src.3mf", original=f' {other}="84003"')
    before = src.read_bytes()
    data = inspect_paint(src)
    result = write(src, channel=key, state=1)
    assert result["native_acceptance"] is False and result["thumbnails_stale"]
    assert src.read_bytes() == before
    after = inspect_paint(result["path"], 0)
    a, b = data["meshes"][0], after["meshes"][0]
    assert a["geometry_sha256"] == b["geometry_sha256"] == result["geometry_sha256"]
    assert b["channels"][other]["sha256"] == a["channels"][other]["sha256"]
    assert b["channels"][other]["split_faces"] == 1
    assert b["channels"][key]["truncated"] and b["channels"][key]["indices"] == []
    with ZipFile(src) as zin, ZipFile(result["path"]) as zout:
        for entry in zin.namelist():
            if entry != MEMBER:
                assert zin.read(entry) == zout.read(entry)
    with pytest.raises(ValueError, match="already exists"):
        write(src, channel=key, state=1)


def test_replace_and_erase_need_explicit_permission(tmp_path):
    src = cube(tmp_path / "src.3mf", original=' paint_color="84003"')
    with pytest.raises(ValueError, match="replaced"):
        write(src, state=0)
    with pytest.raises(ValueError, match="replaced"):
        write(src, state=1)
    assert not (tmp_path / "out/p.3mf").exists()
    erased = write(src, state=0, replace=True)
    assert inspect_paint(erased["path"])["annotated_faces"]["paint_color"] == 0
    replaced = write(src, state=3, replace=True, name="three.3mf")
    assert inspect_paint(replaced["path"])["meshes"][0]["channels"]["paint_color"]["leaf_states"] == {3: 1}


@pytest.mark.parametrize("kwargs", [
    {"faces": []}, {"faces": [2]}, {"faces": [1, 1]}, {"faces": [False]}, {"faces": [-1]},
    {"faces": list(range(4097))}, {"member": "3D/Objects/../../x.model"}, {"mesh_id": "2"},
    {"name": "../evil.3mf"}, {"name": "NUL.3mf"}, {"name": "x.gcode.3mf"},
    {"expected_sha256": "d" * 64}, {"expected_sha256": "d" * 63}, {"state": True},
    {"state": 4}, {"channel": "other"}, {"channel": "paint_seam", "state": 3}, {"replace": 1},
    {"channel": "paint_fuzzy_skin", "state": 2},
])
def test_bad_request_creates_nothing(tmp_path, kwargs):
    src = cube(tmp_path / "src.3mf")
    with pytest.raises(ValueError):
        write(src, **kwargs)
    assert not (tmp_path / "out").exists()


def test_shared_component_declined_even_if_only_one_instance_selected(tmp_path):
    src = cube(tmp_path / "src.3mf", shared=True)
    with pytest.raises(ValueError, match="shared mesh"):
        write(src)


@pytest.mark.parametrize("extra", [
    {"Metadata/plate_1.gcode": "not a valid unsliced source"},
    {"Metadata/model_settings.config": '<config><metadata key="gcode_file" value="file"/></config>'},
    {"Metadata/project_settings.config": '{"filament_settings_id":["A"],"printer_settings_id":"P","post_process":["x"]}'},
    {"Metadata/project_settings.config": '{"filament_settings_id":["A"],"printer_settings_id":"P","post_process":[],"post_process":[]}'},
    {"3D/_rels/model.rels": '<Relationships><Relationship TargetMode="External" Target="https://example.invalid/"/></Relationships>'},
    {"../item": "x"}, {"code.bat": ""}, {"a//b": "x"},
])
def test_saved_project_rejects_slices_external_relationships_and_scripts(tmp_path, extra):
    src = cube(tmp_path / "a.3mf", result=extra)
    with ZipFile(src) as z, pytest.raises(ValueError):
        check_project(z)


def test_raw_backslash_member_before_platform_normalization(tmp_path):
    src = cube(tmp_path / "a.3mf", result={"bad/member": "x"})
    # Windows normalizes zip member separators during writestr/reading.
    src.write_bytes(src.read_bytes().replace(b"bad/member", b"bad\\member"))
    with ZipFile(src) as z, pytest.raises(ValueError):
        check_project(z)
