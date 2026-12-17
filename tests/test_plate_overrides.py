from zipfile import ZipFile
import json
from pathlib import Path
import pytest
from bambu_mcp.projects import ProjectFiles


def fixture(path, first='', second='', count=1):
    with ZipFile(path, 'x') as z:
        z.writestr('Metadata/project_settings.config', json.dumps({
            'curr_bed_type':'Textured PEI Plate', 'print_sequence':'by layer', 'layer_height':'0.16'}))
        z.writestr('Metadata/model_settings.config',
            '<config><object id="3"><metadata key="wall_loops" value="3"/>'
            '<part id="2" subtype="modifier_part"><metadata key="wall_loops" value="4"/></part></object>'
            '<plate><metadata key="plater_id" value="1"/>' + first +
            '<model_instance><metadata key="object_id" value="3"/></model_instance>'*count +
            '</plate><plate><metadata key="plater_id" value="2"/>' + second + '</plate></config>')
    return ProjectFiles(path.parent / "copies", {'wall_loops':{}})


def test_read_plate_with_a_different_surface_and_preserve_global(tmp_path):
    src = tmp_path / "local.3mf"
    f = fixture(src, '<metadata key="bed_type" value="High Temp Plate"/>'
                     '<metadata key="print_sequence" value="by object"/>'
                     '<metadata key="first_layer_print_sequence" value="2 1"/>')
    keys = ["curr_bed_type","print_sequence","first_layer_print_sequence","wall_loops"]
    raw = f.effective(src, keys=keys)
    one = f.effective(src,"3","2",keys,"1")
    two = f.effective(src,keys=keys,plate_id="2")
    assert one["settings"] == {"curr_bed_type":"High Temp Plate","print_sequence":"by object",
                              "first_layer_print_sequence":"2 1","wall_loops":"4"}
    assert one["origins"]["curr_bed_type"]["scope"] == "plate"
    assert one["origins"]["wall_loops"]["scope"] == "part"
    assert raw["settings"] == two["settings"] == {"curr_bed_type":"Textured PEI Plate","print_sequence":"by layer"}
    assert f.structure(src)["plates"][0]["overrides"]["curr_bed_type"] == "High Temp Plate"
    assert not one["final_slice_effective_values_verified"]


@pytest.mark.parametrize("plate,obj", [("2", "3"), ("3", None), ("",None), (True,None)])
def test_plate_and_object_must_correspond(tmp_path, plate,obj):
    src = tmp_path / "local.3mf"
    f = fixture(src)
    with pytest.raises(ValueError):
        f.effective(src,obj,plate_id=plate)


def test_structure_reports_instance_truncation(tmp_path):
    src = tmp_path / "many.3mf"
    result = fixture(src,count=201).structure(src)
    assert result["truncated"] and result["plates"][0]["instance_count"] == 201
    assert len(result["plates"][0]["instances"]) == 200
