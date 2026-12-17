from pathlib import Path
import json
import zipfile

import pytest

from bambu_mcp.machine_context import summarize, saved_machine_context


def machine():
    return dict(printer_model="Bambu Lab H2C", printer_variant="0.4",
                nozzle_diameter=["0.4","0.4"], nozzle_volume_type=["Standard","Standard"],
                extruder_max_nozzle_count=["1","6"], support_fast_purge_mode="0",
                prime_volume_mode="Saving", filament_colour=["#FFFFFF"],
                filament_settings_id=["Bambu PLA Basic @BBL H2C"],
                filament_extruder_variant=["Direct Drive Standard","Direct Drive High Flow","Direct Drive E3D High Flow"],
                filament_self_index=["1","1","1"], filament_max_volumetric_speed=["25","40","40"],
                extruder_printable_height=["320","325"], extruder_printable_area=["0x0,325x0","25x0,330x0"])


def test_dual_extruder_material_is_not_nozzle_or_ams_index():
    r=summarize(machine())
    assert [k["max_nozzles"] for k in r["extruders"]] == [1,6]
    assert [k["extruder_printable_height"] for k in r["extruders"]] == ["320","325"]
    assert r["predicted_purge_dialog_choices"] == ["Default","Saving"]
    assert len(r["materials"]) == 1
    assert [x["filament_max_volumetric_speed"] for x in r["materials"][0]["variants"]] == ["25","40","40"]
    assert r["have_multiple_extruders"] and not r["physical_nozzles_verified"] and not r["slot_mapping_verified"]


def test_two_single_nozzle_tools_do_not_imply_saving_mode():
    r=summarize({**machine(),"extruder_max_nozzle_count":["1","1"]})
    assert r["have_multiple_extruders"] and r["predicted_purge_dialog_choices"] == []
    assert r["cautions"]


def test_fast_mode_takes_priority_and_does_not_imply_slot_mapping():
    r=summarize({**machine(),"support_fast_purge_mode":"1","ams_filament_load_time_n3f_s":"18",
                 "ams_filament_unload_time_n3f_s":"19","default_ams_type":"2"})
    assert r["predicted_purge_dialog_choices"] == ["Default","Fast"]
    assert r["estimation_only_ams_times"]=={"n3f_s":{"load_seconds":"18","unload_seconds":"19"}}
    assert r["slot_mapping_verified"] is False


@pytest.mark.parametrize("owner", [[], ["1"], ["1","1","0"], [True,True,True], ["1","2","1"], None])
def test_unknown_material_blocks_are_not_guessed(owner):
    data=summarize({**machine(),"filament_self_index":owner})
    assert data["materials"][0]["variants"] is None


@pytest.mark.parametrize("caps", [["0","1"],["1"],None,["2x","1"],["1",False],["1","99999"]])
def test_malformed_capacity_is_unknown(caps):
    data=summarize({**machine(),"extruder_max_nozzle_count":caps})
    assert data["predicted_purge_dialog_choices"] is None


def test_preserve_one_row_per_material_and_virtual_mix():
    s={**machine(),"filament_colour":["#FFFFFF","#FFFF00","#FFEE22"],"filament_is_mixed":["0","0","1"],
       "filament_extruder_variant":["std","high","std","std"],"filament_self_index":["1","1","2","3"],
       "filament_max_volumetric_speed":["21","40","22","23"]}
    got=summarize(s)
    assert [len(row["variants"]) for row in got["materials"]] == [2,1,1]
    assert got["materials"][-1]["variants"][0]["filament_max_volumetric_speed"]=="23"
    assert any("Virtual mixed" in line for line in got["cautions"])


def test_version_rejected_and_opaque_fields_not_reflected(tmp_path):
    for version in ["02.08.04.57", "02.09.02.65"]:
        fn=tmp_path/(version+".3mf")
        with zipfile.ZipFile(fn,"x") as z:
            z.writestr("3D/3dmodel.model",f'<model><metadata name="Application">BambuStudio-{version}</metadata></model>')
            z.writestr("Metadata/project_settings.config",json.dumps({**machine(),"machine_start_gcode":"DO_NOT_ECHO"}))
        if version=="02.09.02.65":
            result=saved_machine_context(fn)
            assert "DO_NOT_ECHO" not in str(result) and not result["print_ready"]
        else:
            with pytest.raises(ValueError,match="format"):
                saved_machine_context(fn)


def test_read_real_machine_change_and_nozzle_mapping():
    root=Path(__file__).resolve().parents[1]/"artifacts/native-20261213-r2"
    if not (root/"gui-e/011-saving.3mf").exists():
        pytest.skip("native material fixtures not in release package")
    a=saved_machine_context(root/"gui-e/011-saving.3mf")
    b=saved_machine_context(root/"gui-c/004-p2s.3mf")
    assert a["saved_prime_volume_mode"]=="Saving" and a["extruders"][1]["max_nozzles"]==6
    assert b["layer_height_comparison"]["differs_from_name"]
    assert b["layer_height_comparison"]["saved_mm"] == 0.16
    assert b["materials"][0]["variants"][0]["filament_max_volumetric_speed"] == "21"
