"""Cross-page regression cases from the private A1 0.4 Studio test profile."""
import pytest
from bambu_mcp.conditions import explain_conditions, NEW_VERSION, RULES as ORIGINAL
from bambu_mcp.conditions_29 import RULES


def one(key, **settings):
    return explain_conditions([key], settings, NEW_VERSION)["parameters"][0]


@pytest.mark.parametrize("key", list(RULES))
def test_rule_is_version_bound_and_unknown_without_its_context(key):
    result = one(key)
    assert key not in ORIGINAL
    assert result["predicted_visible"] is None and result["predicted_enabled"] is None
    assert result["reason"] == "prerequisites_unknown"
    assert len(result["source"]["sha256"]) == 64
    assert "7aff212e8ab491fb29065973e65de5e5fe0918b8" in result["source"]["url"]
    assert not result["field_presence_verified"]
    assert all(x == {"status": "missing", "value": None} for x in result["dependencies"].values())
    old = explain_conditions([key], {}, "02.08.04.57")["parameters"][0]
    assert old["reason"] == "rule_not_covered" and old["source"] is None


@pytest.mark.parametrize("key,dim,settings,expected", [
    ("seam_placement_away_from_overhangs", "visible", {"seam_position": "back"}, True),
    ("seam_placement_away_from_overhangs", "visible", {"seam_position": "rear"}, None),
    ("seam_placement_away_from_overhangs", "enabled", {"wall_loops": 0}, False),
    ("seam_slope_type", "visible", {"override_filament_scarf_seam_setting": "0"}, False),
    ("xy_hole_compensation", "enabled", {"enable_circle_compensation": 1}, False),
    ("circle_compensation_manual_offset", "visible", {"enable_circle_compensation": "1"}, True),
    ("max_travel_detour_distance", "visible", {"reduce_crossing_wall": ["1"]}, True),
    ("sparse_infill_anchor", "visible", {"sparse_infill_density": "0%"}, False),
    ("sparse_infill_anchor", "visible", {"sparse_infill_density": "15%", "sparse_infill_anchor_max": "0"}, False),
    ("sparse_infill_anchor", "visible", {"sparse_infill_density": "15%", "sparse_infill_anchor_max": "20"}, True),
    ("sparse_infill_pattern", "visible", {"sparse_infill_density": "101%"}, None),
    ("infill_shift_step", "visible", {"sparse_infill_density": 10, "sparse_infill_pattern": "crosszag"}, True),
    ("infill_rotate_step", "visible", {"sparse_infill_density": 10, "sparse_infill_pattern": "zig-zag"}, False),
    ("infill_rotate_step", "visible", {"sparse_infill_density": 10, "sparse_infill_pattern": "zigzag"}, True),
    ("conformal_pole", "visible", {"sparse_infill_density": 10, "sparse_infill_pattern": "grid"}, False),
    ("top_shell_thickness", "enabled", {"spiral_mode": "1", "top_shell_layers": "4"}, False),
    ("top_surface_density", "enabled", {"bottom_shell_layers": "0", "top_shell_layers": "5"}, True),
    ("detect_floating_vertical_shell", "visible", {"detect_narrow_internal_solid_infill": True}, True),
    ("support_style", "enabled", {"enable_support": False, "raft_layers": 1}, True),
    ("raft_contact_distance", "visible", {"raft_layers": "2", "support_top_z_distance": "0.2"}, True),
    ("raft_contact_distance", "visible", {"raft_layers": "2", "support_top_z_distance": "0"}, False),
    ("support_interface_filament", "enabled", {"enable_support": True, "support_interface_top_layers": "0",
                                               "support_interface_bottom_layers": "0"}, False),
    ("support_interface_filament", "enabled", {"enable_support": True, "support_interface_top_layers": "2"}, True),
    ("support_interface_not_for_body", "visible", {"support_interface_filament": "2", "support_filament": "0"}, True),
    ("support_interface_not_for_body", "visible", {"support_interface_filament": "2", "support_filament": "1"}, False),
    ("support_ironing_flow", "visible", {"enable_support_ironing": True, "raft_layers": "2"}, True),
    ("overhang_3_4_speed", "visible", {"enable_overhang_speed": [0]}, False),
    ("slowdown_end_acc", "visible", {"enable_height_slowdown": ["0", "1"]}, None),
    ("brim_width", "enabled", {"brim_type": "auto_brim"}, False),
    ("brim_width", "enabled", {"brim_type": "outer_only"}, True),
    ("prime_tower_width", "enabled", {"enable_prime_tower": "1", "prime_tower_rib_wall": "1"}, False),
    ("prime_tower_width", "visible", {"enable_prime_tower": "1", "prime_tower_rib_wall": "1"}, True),
    ("flush_into_objects", "visible", {"is_global_config": True}, False),
    ("flush_into_objects", "enabled", {"enable_prime_tower": False}, False),
    ("fuzzy_skin_noise_type", "visible", {"fuzzy_skin": "none"}, True),
    ("fuzzy_skin_noise_type", "visible", {"fuzzy_skin": "disabled_fuzzy"}, False),
    ("fuzzy_skin_scale", "visible", {"fuzzy_skin": "external", "fuzzy_skin_noise_type": "voronoi"}, True),
    ("fuzzy_skin_octaves", "visible", {"fuzzy_skin": "external", "fuzzy_skin_noise_type": "voronoi"}, False),
    ("fuzzy_skin_persistence", "visible", {"fuzzy_skin": "external", "fuzzy_skin_noise_type": "perlin"}, True),
    ("interlocking_orientation", "visible", {"interlocking_beam": "1"}, True),
    ("mmu_segmented_region_interlocking_depth", "visible", {"interlocking_beam": "1"}, False),
    ("filament_overhang_1_4_speed", "visible", {"override_process_overhang_speed": "0"}, False),
    ("slow_down_min_speed", "enabled", {"slow_down_for_layer_cooling": ["0"]}, False),
    ("overhang_fan_speed", "enabled", {"enable_overhang_bridge_fan": True}, True),
    ("wipe", "enabled", {"use_firmware_retraction": False, "retraction_length": ["0.6"]}, True),
    ("wipe_distance", "enabled", {"use_firmware_retraction": False, "retraction_length": "0", "wipe": True}, False),
    ("pressure_advance", "visible", {"is_BBL_printer": True}, False),
    ("cooling_filter_enabled", "visible", {"is_BBL_printer": True, "support_cooling_filter": True}, True),
])
def test_dependency_cases(key, dim, settings, expected):
    assert one(key, **settings)["predicted_" + dim] is expected


@pytest.mark.parametrize("value", [True, -1, [0, 1], "0.5", 0.5, "1e3", "2 ", 900000000, [], {}, "nan", "auto"])
def test_ambiguous_integer_stays_unknown(value):
    assert one("seam_position", wall_loops=value)["predicted_enabled"] is None


def test_warning_survives_when_toggle_prediction_is_definite():
    state = one("support_interface_speed", enable_support=1, support_interface_top_layers=0,
                support_interface_bottom_layers=0)
    assert state["predicted_visible"] is False and state["native_caveat"]
