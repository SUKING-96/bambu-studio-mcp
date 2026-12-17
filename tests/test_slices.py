"""Exercise actual archive parsing; generated fixtures contain no device IO."""
from hashlib import md5
import json
from pathlib import Path
import zipfile
import pytest


def gcode(z=(0.2, 0.36, 0.52), declared=3):
    text = f"; HEADER_BLOCK_START\n; BambuStudio 02.08.04.57\n; model printing time: 1m 2s; total estimated time: 2m 4s\n; total layer number: {declared}\n; max_z_height: {max(z)}\n; HEADER_BLOCK_END\n"
    text += "; LAYER_HEIGHT: 123\n"  # Standalone annotation is not a layer.
    for i, height in enumerate(z):
        h = 0.2 if i == 0 else height-z[i-1]
        text += f"; CHANGE_LAYER\n; Z_HEIGHT: {height}\n; LAYER_HEIGHT: {h:.6f}\nG1 X1 E0.1\n"
    return text.encode()


def archive(path, plate_numbers=(1,), declared=3, bad_md5=False):
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        plates = []
        for n in plate_numbers:
            code = gcode(declared=declared)
            z.writestr(f"Metadata/plate_{n}.gcode", code)
            z.writestr(f"Metadata/plate_{n}.gcode.md5", "0"*32 if bad_md5 else md5(code).hexdigest())
            plates.append(f'<plate><metadata key="index" value="{n}"/><metadata key="prediction" value="124"/><metadata key="weight" value="3.76"/><warning msg="not_support_traditional_timelapse" level="2" error_code="10018003"/><filament id="1" type="PLA" used_g="3.76" used_m="1.24"/></plate>')
        z.writestr("Metadata/slice_info.config", "<config>" + "".join(plates) + "</config>")
        z.writestr("Metadata/project_settings.config", json.dumps({"printer_model":"Bambu Lab A1","layer_height":"0.16","initial_layer_print_height":"0.2"}))
    return path


def inspect(*args, **kwargs):
    from bambu_mcp.slices import inspect_slice
    return inspect_slice(*args, **kwargs)


def test_export_summary_pairs_real_layers_and_keeps_warnings(tmp_path):
    path = archive(tmp_path / "sample.gcode.3mf")
    report = inspect(path)
    assert report["contains_sliced_toolpath"]
    plate = report["plates"][0]
    assert plate["toolpath"]["layer_count"] == 3
    assert plate["toolpath"]["first_z_mm"] == 0.2
    assert plate["toolpath"]["last_z_mm"] == 0.52
    assert plate["estimated_total_seconds"] == 124
    assert plate["warnings"][0]["msg"] == "not_support_traditional_timelapse"
    assert plate["checks"]["md5_matches"] is True
    assert report["physical_verified"] is False


def test_multiple_plates_are_all_returned_and_selection_is_explicit(tmp_path):
    path = archive(tmp_path / "multi.3mf", (1, 2))
    assert [p["index"] for p in inspect(path)["plates"]] == [1, 2]
    assert [p["index"] for p in inspect(path, plate_index=2)["plates"]] == [2]
    with pytest.raises(ValueError, match="plate"): inspect(path, plate_index=9)


def test_bad_header_count_and_checksum_are_reported_not_accepted(tmp_path):
    report = inspect(archive(tmp_path / "bad.3mf", declared=99, bad_md5=True))
    plate = report["plates"][0]
    assert plate["checks"]["declared_layer_count_matches"] is False
    assert plate["checks"]["md5_matches"] is False
    assert plate["issues"]


def test_unsliced_project_is_not_a_successful_slice(tmp_path):
    path = tmp_path / "unsliced.3mf"
    with zipfile.ZipFile(path, "w") as z: z.writestr("3D/3dmodel.model", "mesh")
    report = inspect(path)
    assert report["contains_sliced_toolpath"] is False
    assert report["plates"] == []
    assert report["issues"]


def test_layer_sample_is_bounded_while_full_count_is_computed(tmp_path):
    report = inspect(archive(tmp_path / "bounded.3mf"), layer_limit=1)
    toolpath = report["plates"][0]["toolpath"]
    assert toolpath["layer_count"] == 3
    assert len(toolpath["layers_sample"]) == 1
    assert toolpath["sample_truncated"]


def test_raw_gcode_is_read_without_executing_it(tmp_path):
    path = tmp_path / "standalone.gcode"
    path.write_bytes(gcode())
    report = inspect(path)
    assert report["plates"][0]["toolpath"]["layer_count"] == 3
    assert list(tmp_path.iterdir()) == [path]


def test_unsafe_members_and_oversize_gcode_are_rejected(tmp_path, monkeypatch):
    path = archive(tmp_path / "unsafe.3mf")
    with zipfile.ZipFile(path, "a") as z: z.writestr("../outside.gcode", "G28")
    with pytest.raises(ValueError, match="member"): inspect(path)
    path = archive(tmp_path / "large.3mf")
    import bambu_mcp.slices as module
    monkeypatch.setattr(module, "MAX_GCODE_BYTES", 10)
    with pytest.raises(ValueError, match="limit|large"): inspect(path)


def test_small_float_annotation_error_does_not_corrupt_z_evidence(tmp_path):
    path = tmp_path / "rounding.gcode"
    code = gcode().replace(b"LAYER_HEIGHT: 0.160000", b"LAYER_HEIGHT: 0.160002")
    path.write_bytes(code)
    report = inspect(path)
    assert report["plates"][0]["checks"]["z_matches_header"] is True


def test_metadata_plate_without_toolpath_remains_visible_as_a_gap(tmp_path):
    path = archive(tmp_path / "missing.3mf", ())
    with zipfile.ZipFile(path) as z: contents = {n:z.read(n) for n in z.namelist()}
    contents["Metadata/slice_info.config"] = b'<config><plate><metadata key="index" value="2"/></plate></config>'
    with zipfile.ZipFile(path, "w") as z:
        for n, data in contents.items(): z.writestr(n, data)
    plate = inspect(path)["plates"][0]
    assert plate["index"] == 2
    assert plate["toolpath"] is None
    assert plate["issues"]


def test_excess_metadata_warnings_are_not_silently_dropped(tmp_path):
    path=archive(tmp_path/'many-warnings.3mf')
    with zipfile.ZipFile(path) as z: contents={n:z.read(n) for n in z.namelist()}
    contents['Metadata/slice_info.config']=('<config><plate><metadata key="index" value="1"/>'+('<warning msg="review"/>'*201)+'</plate></config>').encode()
    with zipfile.ZipFile(path,'w') as z:
        for n,v in contents.items(): z.writestr(n,v)
    with pytest.raises(ValueError,match='warning|metadata'):
        inspect(path)


def test_invalid_xml_and_zip_are_normalized_to_actionable_errors(tmp_path):
    path=tmp_path/'bad.3mf'; path.write_bytes(b'not a zip')
    with pytest.raises(ValueError,match='invalid|corrupt'):
        inspect(path)
