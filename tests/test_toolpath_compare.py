"""Saved file comparison must not depend on a device or execute commands."""
from hashlib import md5, sha256
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile
import json

import pytest
from bambu_mcp.toolpath_compare import compare_toolpaths, signatures


def code(acc=800, feed=1500, label="Support interface"):
    return (f"; BambuStudio 02.09.02.65\n; total layer number: 1\n; max_z_height: 0.20\n"
            f"; CHANGE_LAYER\n; Z_HEIGHT: 0.2\n; LAYER_HEIGHT: 0.2\nM204 S{acc}\n"
            f"; FEATURE: {label}\nG1 X1 F{feed} ; just a comment\n; TYPE:wall\nG02 X2\n").encode()


def sample(tmp_path, name, data):
    file = tmp_path / (name+".gcode")
    file.write_bytes(data)
    return file


def archive(tmp_path,name,data,*,checksum=None,layer_height="0.16",member="Metadata/plate_2.gcode",extra=False):
    file = tmp_path / (name+".gcode.3mf")
    with ZipFile(file,"x") as out:
        out.writestr(member,data)
        out.writestr(member+".md5",checksum if checksum is not None else md5(data).hexdigest())
        out.writestr("Metadata/project_settings.config",json.dumps({"layer_height":layer_height}))
        if extra:
            out.writestr("other.gcode",data)
    return file


def test_comments_and_line_endings_do_not_obscure_equivalent_commands(tmp_path):
    a=sample(tmp_path,"a",code())
    b=sample(tmp_path,"b",b"\xef\xbb\xbf"+code().replace(b"\n",b"\r\n").replace(b"just a comment", b"changed"))
    result=compare_toolpaths(a,b)
    assert result["source"]["sha256"]!=result["target"]["sha256"]
    assert result["commands_equal"] and result["motions_equal"]
    assert not result["changed_feature_motion"] and not result["changed_opcode_sequences"]
    assert not result["source"]["all_checks_verified"]
    assert result["source"]["checks"]["md5_matches"] is None
    assert not result["physical_verified"] and not result["print_ready"] and result["hardware_commands"]==0
    assert result["target"]["motions"]["lines"]==2
    assert "G1 X1" not in json.dumps(result)


def test_same_motion_different_acceleration(tmp_path):
    a=archive(tmp_path,"a",code())
    b=archive(tmp_path,"b",code(acc=1200),layer_height="0.2")
    result=compare_toolpaths(a,b,2,2)
    assert result["source"]["all_checks_verified"] and result["target"]["all_checks_verified"]
    assert not result["commands_equal"] and result["motions_equal"]
    assert result["different_basic_settings"]==["layer_height"]
    assert not result["changed_feature_motion"]
    assert result["changed_opcode_sequences"]==[{"key":"M204","before_lines":1,"after_lines":1}]


def test_changed_feed_and_unchanged_wall_are_distinguished(tmp_path):
    a,b=sample(tmp_path,"a",code()),sample(tmp_path,"b",code(feed=1720))
    result=compare_toolpaths(a,b)
    assert not result["commands_equal"] and not result["motions_equal"]
    assert [v["key"] for v in result["changed_feature_motion"]]==["FEATURE:Support interface"]
    assert [v["key"] for v in result["changed_opcode_sequences"]]==["G1"]
    # Different annotation and equal commands are possible at the same time.
    c=sample(tmp_path,"c",code(label="Support"))
    result=compare_toolpaths(a,c)
    assert result["commands_equal"] and len(result["changed_feature_motion"])==2


@pytest.mark.parametrize("plate",[0,1,False,True,None,1.0,"2",-1])
def test_plate_binding(tmp_path,plate):
    a=archive(tmp_path,"a",code())
    with pytest.raises(ValueError,match="plate"):
        compare_toolpaths(a,a,plate,2)


def test_checksum_mismatch_ambiguity_and_missing_motion_are_not_successes(tmp_path):
    plain=sample(tmp_path,"a",code())
    altered=archive(tmp_path,"b",code(),checksum="0"*32)
    extra=archive(tmp_path,"c",code(),extra=True)
    with pytest.raises(ValueError,match="checksum"):
        compare_toolpaths(plain,altered,1,2)
    with pytest.raises(ValueError,match="ambiguous"):
        compare_toolpaths(plain,extra,1,2)
    with pytest.raises(ValueError,match="motion"):
        compare_toolpaths(plain,sample(tmp_path,"d",b"; G1 X0\nM204 S800\n"))
    with pytest.raises(ValueError,match="changed"):
        signatures(BytesIO(code()),"0"*64)


@pytest.mark.parametrize("label",["x"*129,"a\u202eb","a\x01b"])
def test_reject_pathological_feature_labels(label):
    data=code(label=label)
    with pytest.raises(ValueError,match="label"):
        signatures(BytesIO(data),sha256(data).hexdigest())


def test_reinspect_bridge_and_non_triggered_counterexample():
    base=Path(__file__).resolve().parents[1]/"artifacts/native-20261213-r2/triggers/bridge-02/native-slices"
    def trial(name):
        return base/name/"out/slice.gcode.3mf"
    if not trial("normal").exists():
        pytest.skip("development-only bridge records")
    changed=compare_toolpaths(trial("normal"),trial("interface_speed"))
    inactive=compare_toolpaths(trial("no_contact"),trial("interface_speed_off"))
    acc=compare_toolpaths(trial("base"),trial("zero_accel"))
    assert [x["key"] for x in changed["changed_feature_motion"]]==["FEATURE:Support interface"]
    assert inactive["motions_equal"] and inactive["commands_equal"]
    assert acc["motions_equal"] and not acc["commands_equal"]
    assert [x["key"] for x in acc["changed_opcode_sequences"]]==["M204"]
