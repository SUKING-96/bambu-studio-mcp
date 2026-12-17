"""Cross-check the saved variants and controls exercised on 2.9.2.65."""
import pytest
from bambu_mcp.conditions import explain_conditions
from bambu_mcp import conditions_29 as c


def result(key, **settings):
    return explain_conditions([key], settings, "02.09.02.65")["parameters"][0]


@pytest.mark.parametrize("key, context,visible,enabled", [
    ("top_area_threshold", {"top_one_wall_type":"all top","user_mode":"advanced"}, False,None),
    ("top_area_threshold", {"top_one_wall_type":"topmost","user_mode":"develop"}, True,None),
    ("top_area_threshold", {"top_one_wall_type":"not apply","user_mode":"develop"}, False,None),
    ("cooling_perimeter_transition_distance", {"cooling_slowdown_logic":"consistent_surface","slow_down_for_layer_cooling":True},None,True),
    ("cooling_perimeter_transition_distance", {"cooling_slowdown_logic":"consistent_surface","slow_down_for_layer_cooling":0},None,False),
    ("accel_to_decel_factor",{"gcode_flavor":"klipper","accel_to_decel_enable":0},True,False),
    ("accel_to_decel_factor",{"gcode_flavor":"marlin"},False,False),
    ("accel_to_decel_factor",{"gcode_flavor":"other","accel_to_decel_enable":True},None,None),
    ("infill_jerk",{"is_BBL_printer":False,"default_jerk":"0"},True,False),
    ("infill_jerk",{"is_BBL_printer":True,"default_jerk":"8"},False,False),
    ("filament_flush_temp_fast",{"support_fast_purge_mode":"0"},False,None),
    ("filament_flush_temp_fast",{"support_fast_purge_mode":"1"},None,None),
    ("filament_flush_temp_fast",{"support_fast_purge_mode":"1","fast_flush_selected":True},True,None),
    ("filament_flush_temp",{"support_fast_purge_mode":"1","fast_flush_selected":True},False,None),
    ("long_retractions_when_ec",{"is_BBL_printer":True,"have_multiple_extruders":True},True,None),
    ("retraction_distances_when_ec",{"is_BBL_printer":True,"handle_hotend_as_extruder":True,"long_retractions_when_ec":"0"},False,None),
    ("filament_prime_volume", {"prime_volume_mode":"Saving"},None,False),
    ("filament_prime_volume_nc", {"prime_volume_mode":"Fast"},None,True),
    ("filament_prime_volume_nc", {"prime_volume_mode":"invalid"},None,None),
    ("filament_adaptive_volumetric_speed",{"volumetric_speed_coefficients":["0 0 0 0 0 0"]},None,False),
    ("filament_adaptive_volumetric_speed",{"volumetric_speed_coefficients":[""]},None,True),
    ("filament_adaptive_volumetric_speed",{"volumetric_speed_coefficients":["", "0 0 0 0 0 0"]},None,None),
    ("filament_adaptive_volumetric_speed",{"volumetric_speed_coefficients":None},None,None),
    ("machine_load_filament_time", {"have_supported_ams_types":True},False,None),
    ("default_ams_type", {"have_supported_ams_types":True},True,None),
    ("pressure_advance", {"is_BBL_printer":False,"enable_pressure_advance":["1"]},True,True),
    ("nozzle_diameter", {"is_BBL_printer":True,"user_mode":"advanced","multi_nozzle_mode":False},True,False),
    ("silent_mode", {"gcode_flavor":"marlin","user_mode":"advanced"},False,None),
    ("silent_mode", {"gcode_flavor":"marlin","user_mode":"develop"},None,True),
])
def test_two_dimensional_prediction(key,context,visible,enabled):
    item = result(key, **context)
    assert item["predicted_visible"] is visible
    assert item["predicted_enabled"] is enabled
    assert not item["field_presence_verified"]


def test_no_mode_promise_or_2_8_fallback():
    row = result("enable_support_ironing", enable_support=True, support_interface_top_layers=2)
    assert row["mode_resolved"] is False and row["source_mode"] == "comDevelop"
    blocked = result("enable_support_ironing", enable_support=True, support_interface_top_layers=2, user_mode="simple")
    assert blocked["reason"] == "excluded_by_source_mode"
    assert blocked["source_toggle_before_mode"]["enabled"]
    assert explain_conditions(["filament_flush_temp_fast"], {}, "02.08.04.57")["parameters"][0]["reason"] == "rule_not_covered"
    assert result("slow_down_min_speed", slow_down_for_layer_cooling=0)["native_caveat"]


def test_no_caller_expression_or_implicit_ams_inference():
    assert result("default_ams_type", ams_count=2, printer_model="A1")["predicted_visible"] is None
    assert result("filament_flush_temp_fast", prime_volume_mode="Fast")["predicted_visible"] is None
    assert c.parse("volumetric_speed_coefficients", {"volumetric_speed_coefficients":"exec(1)"})["status"] == "invalid"
