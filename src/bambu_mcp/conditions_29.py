"""Reviewed Studio 02.09.02.65 UI toggles. No raw expressions are evaluated.

Inputs are effective settings for one scope/variant. A missing variant or
ambiguous list is deliberately unknown, never silently assigned to slot 1.
"""
from dataclasses import dataclass
from decimal import Decimal
from functools import lru_cache
import re


COMMIT = "7aff212e8ab491fb29065973e65de5e5fe0918b8"
FILES = {
    "ConfigManipulation.cpp": "1b539b734fe27926298db071b79d05d891d75612f273a787ab1cd3b431ecb75c",
    "Tab.cpp": "b8d91e43de445b42a17e41553aa9d02bfa7652fcd339dfb3a61d326b9a533ec2",
}
ENUMS = {
    "top_one_wall_type": {"not apply", "all top", "topmost"},
    "gcode_flavor": {"marlin", "klipper"},
    "prime_volume_mode": {"Default", "Saving", "Fast"},
    "cooling_slowdown_logic": {"uniform_cooling", "consistent_surface"},
    "seam_position": {"aligned", "back", "nearest", "random"},
    "sparse_infill_pattern": set("concentric zig-zag grid line cubic triangles tri-hexagon gyroid "
                                 "honeycomb adaptivecubic alignedrectilinear 3dhoneycomb hilbertcurve "
                                 "archimedeanchords octagramspiral supportcubic lightning crosshatch "
                                 "zigzag crosszag lockedzag 2dlattice".split()),
    "draft_shield": {"disabled", "limited", "enabled"},
    "brim_type": {"auto_brim", "brim_ears", "outer_only", "inner_only", "outer_and_inner", "no_brim"},
    "support_type": {"normal(auto)", "tree(auto)", "normal(manual)", "tree(manual)"},
    "fuzzy_skin": {"none", "external", "all", "allwalls", "disabled_fuzzy"},
    "fuzzy_skin_noise_type": {"classic", "perlin", "billow", "ridgedmulti", "voronoi"},
    "wall_generator": {"classic", "arachne"},
    "ironing_type": {"no ironing", "top", "topmost", "solid"},
}
INTEGERS = set("raft_layers wall_loops top_shell_layers bottom_shell_layers skirt_loops skirt_height "
               "support_interface_top_layers support_interface_bottom_layers support_interface_filament "
               "support_filament enable_long_retraction_when_cut".split())
NUMBERS = {"default_acceleration", "default_jerk", "support_top_z_distance", "retraction_length", "retract_length_toolchange"}
PERCENTS = {"sparse_infill_density", "sparse_infill_anchor_max"}


def parse(key, settings):
    if key == "is_develop_mode" and key not in settings and settings.get("user_mode") in ("simple", "advanced", "develop"):
        return {"status": "known", "value": settings["user_mode"] == "develop"}
    if key not in settings:
        return {"status": "missing", "value": None}
    v = settings[key]
    if isinstance(v, list):
        v = v[0] if len(v) == 1 else None
    output = None
    if key == "volumetric_speed_coefficients":
        # Studio compares the exact saved string. Empty is distinct from missing.
        if isinstance(v, str) and (v == "" or re.fullmatch(r"-?\d+(?:\.\d+)?(?: -?\d+(?:\.\d+)?){5}", v)):
            output = v
    elif key in ENUMS:
        if isinstance(v, str) and v in ENUMS[key]:
            output = v
    elif key in INTEGERS | NUMBERS | PERCENTS:
        if type(v) in (str, int, float) and (not isinstance(v, int) or v.bit_length() < 50):
            raw = str(v)
            if key in PERCENTS:
                raw = raw.removesuffix("%")
            if key in INTEGERS:
                if re.fullmatch(r"(?:0|[1-9][0-9]{0,7})", raw):
                    output = int(raw)
            elif re.fullmatch(r"\d{1,9}(?:\.\d{1,12})?", raw):
                if key != "sparse_infill_density" or Decimal(raw) <= 100:
                    output = float(raw)
    elif type(v) is bool:
        output = v
    elif type(v) is int and v in (0, 1):
        output = bool(v)
    elif type(v) is str and v in ("0", "1"):
        output = v == "1"
    return {"status": "invalid" if output is None else "known", "value": output}


@dataclass(frozen=True)
class Predicate:
    op: str
    args: tuple

    def __and__(self, other):
        return Predicate("and", (self, other))

    def __or__(self, other):
        return Predicate("or", (self, other))

    def __invert__(self):
        return Predicate("not", (self,))

    def test(self, settings, deps):
        if self.op in ("and", "or", "not"):
            values = [child.test(settings, deps) for child in self.args]
            if self.op == "not":
                return None if values[0] is None else not values[0]
            dominating = self.op == "or"
            if dominating in values:
                return dominating
            return None if None in values else not dominating
        key, *options = self.args
        dependency = deps.setdefault(key, parse(key, settings))
        value = dependency["value"]
        if value is None:
            return None
        if self.op == "bool":
            return value
        if self.op == "in":
            return value in options
        if self.op == "gt":
            return value > options[0]
        raise ValueError("unregistered predicate")

    def describe(self):
        if self.op == "not":
            return "!(" + self.args[0].describe() + ")"
        if self.op in ("and", "or"):
            return "(" + (" && " if self.op == "and" else " || ").join(p.describe() for p in self.args) + ")"
        key, *options = self.args
        if self.op == "gt":
            return f"{key} > {options[0]}"
        if self.op == "in":
            return f"{key} in {options}"
        return key


def flag(key):
    return Predicate("bool", (key,))


def gt(key, limit=0):
    return Predicate("gt", (key, limit))


def one(key, *values):
    return Predicate("in", (key, *values))


RULES = {}


def bind(keys, lines, *, show=None, enable=None, file="ConfigManipulation.cpp"):
    for key in keys.split():
        if key in RULES:
            raise ValueError(f"duplicate rule: {key}")
        RULES[key] = (file, lines, show, enable)


def process():
    bind("top_area_threshold", (267, 269), show=~one("top_one_wall_type", "not apply"))
    third_party = ~flag("is_BBL_printer")
    bind("default_jerk", (931, 936), show=third_party)
    bind("outer_wall_jerk inner_wall_jerk infill_jerk top_surface_jerk initial_layer_jerk travel_jerk",
         (931, 940), show=third_party, enable=third_party & gt("default_jerk"))
    klipper = one("gcode_flavor", "klipper")
    bind("accel_to_decel_enable", (1108, 1118), show=klipper)
    bind("accel_to_decel_factor", (1108, 1118), show=klipper, enable=klipper & flag("accel_to_decel_enable"))
    supports_interface = flag("have_multiple_extruders") | flag("handle_hotend_as_extruder")
    bind("enable_tower_interface_features", (1062, 1063), show=flag("enable_prime_tower") & supports_interface)
    bind("enable_wrapping_detection", (1141, 1141), show=flag("supports_wrapping_detection"))
    walls = gt("wall_loops")
    fill = gt("sparse_infill_density")
    top, bottom = gt("top_shell_layers"), gt("bottom_shell_layers")
    solid, vase = top | bottom, flag("spiral_mode")
    bind("ensure_vertical_shell_thickness detect_overhang_wall seam_position seam_embedded_headroom "
         "seam_gap wipe_speed wall_sequence outer_wall_line_width inner_wall_speed outer_wall_speed "
         "small_perimeter_speed small_perimeter_threshold", (844, 848), enable=walls)
    bind("gap_infill_speed", (922, 922), enable=walls)
    bind("seam_placement_away_from_overhangs", (844, 851), enable=walls,
         show=one("seam_position", "aligned", "back"))
    bind("sparse_infill_pattern sparse_infill_anchor_max infill_combination minimum_sparse_infill_area "
         "sparse_infill_filament", (853, 857), show=fill)
    bind("sparse_infill_anchor", (853, 869), show=fill & gt("sparse_infill_anchor_max"))
    pattern = "sparse_infill_pattern"
    bind("fill_multiline", (853, 866), show=fill & one(pattern, "cubic", "grid", "zig-zag", "tri-hexagon",
         "alignedrectilinear", "gyroid", "honeycomb", "lightning", "3dhoneycomb", "adaptivecubic", "supportcubic"))
    conformal = fill & one(pattern, "zigzag", "crosszag", "lockedzag", "zig-zag", "alignedrectilinear")
    bind("conformal_infill", (872, 877), show=conformal)
    bind("conformal_stagger conformal_link_keep_layers conformal_link_flip_layers conformal_pole "
         "conformal_ray_count conformal_hub_radius", (872, 885), show=conformal & flag("conformal_infill"))
    bind("infill_instead_top_bottom_surfaces skeleton_infill_density skin_infill_density infill_lock_depth "
         "skin_infill_depth skin_infill_line_width skeleton_infill_line_width locked_skin_infill_pattern "
         "locked_skeleton_infill_pattern", (872, 888), show=fill & one(pattern, "lockedzag"))
    bind("infill_rotate_step", (890, 892), show=fill & one(pattern, "zigzag"))
    bind("infill_shift_step", (872, 893), show=fill & one(pattern, "crosszag", "lockedzag"))
    bind("symmetric_infill_y_axis", (872, 894), show=fill & one(pattern, "crosszag", "lockedzag", "zigzag"))
    bind("sparse_infill_lattice_angle_1 sparse_infill_lattice_angle_2", (896, 897), show=fill & one(pattern, "2dlattice"))
    bind("periodic_modifier_skip_layers periodic_modifier_apply_layers", (899, 901), show=flag("periodic_modifier"))
    bind("spiral_mode_smooth", (903, 904), show=vase)
    bind("spiral_mode_max_xy_smoothing", (905, 905), show=flag("spiral_mode_smooth"))
    bind("z_direction_outwall_speed_continuous", (903, 906), enable=~vase)
    bind("top_surface_pattern bottom_surface_pattern top_surface_density bottom_surface_density "
         "internal_solid_infill_pattern sub_top_surface_pattern solid_infill_filament", (907, 912), enable=solid)
    bind("infill_direction sparse_infill_line_width bridge_angle sparse_infill_speed bridge_speed", (907, 916),
         enable=fill | solid)
    bind("top_shell_thickness", (903, 918), enable=~vase & top)
    bind("bottom_shell_thickness", (903, 919), enable=~vase & bottom)
    bind("top_surface_line_width top_surface_speed", (903, 925), enable=top | (vase & bottom))
    bind("initial_layer_acceleration outer_wall_acceleration top_surface_acceleration inner_wall_acceleration "
         "sparse_infill_acceleration", (927, 930), enable=gt("default_acceleration"))
    skirt = gt("skirt_loops")
    shield = one("draft_shield", "enabled")
    brim = ~one("brim_type", "no_brim")
    bind("skirt_height", (943, 944), enable=skirt & ~shield)
    bind("skirt_distance draft_shield", (943, 946), enable=skirt)
    bind("brim_object_gap", (948, 949), enable=brim)
    bind("brim_width", (948, 951), enable=one("brim_type", "outer_only", "inner_only", "outer_and_inner"))
    bind("wall_filament", (948, 953), enable=walls | brim)
    bind("inner_wall_line_width", (1011, 1012), enable=walls | skirt | brim)
    support = flag("enable_support")
    raft = gt("raft_layers")
    base = support | raft
    tree = support & one("support_type", "tree(auto)", "tree(manual)")
    interface = base & (gt("support_interface_top_layers") | gt("support_interface_bottom_layers"))
    bind("support_style support_base_pattern support_base_pattern_spacing support_expansion support_angle "
         "support_interface_pattern support_interface_top_layers support_top_z_distance support_bottom_z_distance "
         "support_on_build_plate_only support_remove_small_overhang support_object_xy_distance "
         "support_object_first_layer_gap", (955, 977), enable=base)
    bind("tree_support_branch_diameter tree_support_branch_diameter_angle tree_support_tip_diameter",
         (981, 987), show=tree, enable=tree)
    bind("max_bridge_length", (955, 987), show=tree, enable=base)
    bind("detect_floating_vertical_shell vertical_shell_speed", (990, 991),
         show=flag("detect_narrow_internal_solid_infill"))
    bind("bridge_no_support", (955, 994), enable=base, show=~tree)
    bind("support_bottom_interface_spacing support_interface_bottom_layers", (996, 997), show=~tree)
    bind("support_interface_spacing support_interface_filament support_interface_loop_pattern",
         (955, 1000), enable=interface)
    bind("support_speed", (1003, 1005), show=base | (skirt & (gt("skirt_height", 1) | ~shield)))
    bind("support_interface_speed", (955, 1006), show=interface)
    bind("support_filament", (1011, 1012), enable=base | skirt)
    bind("raft_contact_distance", (955, 1014), show=raft & gt("support_top_z_distance"))
    bind("ironing_pattern ironing_direction ironing_inset", (1016, 1019),
         show=~one("ironing_type", "no ironing"))
    support_ironing = gt("raft_layers", 1) | (support & gt("support_interface_top_layers"))
    bind("enable_support_ironing", (1022, 1023), enable=support_ironing)
    bind("support_ironing_pattern support_ironing_speed support_ironing_flow support_ironing_spacing "
         "support_ironing_direction support_ironing_inset", (1022, 1025),
         show=support_ironing & flag("enable_support_ironing"))
    bind("standby_temperature_delta", (1031, 1032), enable=flag("ooze_prevention"))
    tower = flag("enable_prime_tower")
    rib = tower & flag("prime_tower_rib_wall")
    bind("prime_tower_width", (1034, 1070), show=tower, enable=~rib)
    bind("prime_tower_brim_width prime_tower_skip_points prime_tower_rib_wall prime_tower_infill_gap "
         "prime_tower_enable_framework prime_tower_max_speed prime_tower_acceleration prime_tower_line_width "
         "prime_tower_ramming_line_width prime_tower_wipe_speed prime_tower_wipe_distance "
         "prime_tower_flat_ironing prime_tower_line_ironing prime_tower_ironing_speed prime_tower_side_scrape",
         (1034, 1041), show=tower)
    bind("prime_tower_side_scrape_face prime_tower_side_scrape_length prime_tower_side_scrape_height "
         "prime_tower_side_scrape_speed prime_tower_side_scrape_wall_gap prime_tower_side_scrape_point_spacing "
         "prime_tower_side_scrape_along_length", (1043, 1046), show=tower & flag("prime_tower_side_scrape"))
    bind("prime_tower_feedrate_factor prime_tower_tail_speed_factor prime_tower_tail_slowdown_volume",
         (1048, 1054), show=tower & flag("handle_hotend_as_extruder"))
    bind("wipe_tower_no_sparse_layers", (1065, 1065), show=tower)
    bind("prime_tower_extra_rib_length prime_tower_rib_width prime_tower_fillet_wall", (1067, 1069), show=rib)
    bind("flush_into_infill flush_into_support", (1071, 1072), enable=tower)
    bind("max_travel_detour_distance avoid_crossing_wall_includes_support", (1074, 1076),
         show=flag("reduce_crossing_wall"))
    bind("overhang_1_4_speed overhang_2_4_speed overhang_3_4_speed overhang_4_4_speed",
         (1078, 1080), show=flag("enable_overhang_speed"))
    bind("slowdown_start_height slowdown_start_speed slowdown_start_acc slowdown_end_height "
         "slowdown_end_speed slowdown_end_acc", (1082, 1084), show=flag("enable_height_slowdown"))
    bind("flush_into_objects", (1071, 1086), enable=tower, show=~flag("is_global_config"))
    bind("print_flow_ratio", (1087, 1087), show=~flag("is_global_config"))
    bind("support_interface_not_for_body", (955, 1089), enable=base,
         show=gt("support_interface_filament") & ~gt("support_filament"))
    fuzzy = ~one("fuzzy_skin", "disabled_fuzzy")
    noise = "fuzzy_skin_noise_type"
    bind("fuzzy_skin_thickness fuzzy_skin_point_distance fuzzy_skin_first_layer fuzzy_skin_noise_type "
         "fuzzy_skin_mode", (1091, 1093), show=fuzzy)
    bind("fuzzy_skin_scale", (1091, 1096), show=fuzzy & ~one(noise, "classic"))
    bind("fuzzy_skin_octaves", (1091, 1097), show=fuzzy & ~one(noise, "classic", "voronoi"))
    bind("fuzzy_skin_persistence", (1091, 1098), show=fuzzy & one(noise, "perlin", "billow"))
    bind("wall_distribution_count min_feature_size min_bead_width", (1100, 1103),
         show=one("wall_generator", "arachne"))
    beam = flag("interlocking_beam")
    bind("mmu_segmented_region_interlocking_depth", (1122, 1123), show=~beam)
    bind("interlocking_beam_width interlocking_orientation interlocking_beam_layer_count interlocking_depth "
         "interlocking_boundary_avoidance", (1122, 1128), show=beam)
    circle = flag("enable_circle_compensation")
    bind("xy_hole_compensation xy_contour_compensation", (1130, 1132), enable=~circle)
    bind("circle_compensation_manual_offset", (1130, 1133), show=circle)
    bind("seam_slope_type seam_slope_start_height seam_slope_gap seam_slope_min_length", (1136, 1138),
         show=flag("override_filament_scarf_seam_setting"))


def material_machine():
    def tab(keys, lines, **rules):
        bind(keys, lines, file="Tab.cpp", **rules)
    override = flag("override_process_overhang_speed")
    tab("filament_enable_overhang_speed filament_bridge_speed", (4864, 4866), show=override)
    tab("filament_overhang_1_4_speed filament_overhang_2_4_speed filament_overhang_3_4_speed "
        "filament_overhang_4_4_speed filament_overhang_totally_speed", (4864, 4876),
        show=override & flag("filament_enable_overhang_speed"))
    tab("slow_down_min_speed no_slow_down_for_cooling_on_outwalls cooling_slowdown_logic",
        (5383, 5386), enable=flag("slow_down_for_layer_cooling"))
    tab("cooling_perimeter_transition_distance", (5383, 5395),
        enable=flag("slow_down_for_layer_cooling") & one("cooling_slowdown_logic", "consistent_surface"))
    tab("overhang_fan_speed pre_start_fan_time overhang_fan_threshold", (5397, 5399),
        enable=flag("enable_overhang_bridge_fan"))
    bbl = flag("is_BBL_printer")
    air = flag("support_air_filtration")
    tab("activate_air_filtration", (5401, 5402), show=bbl & air)
    tab("during_print_exhaust_fan_speed complete_print_exhaust_fan_speed", (5401, 5405),
        show=flag("activate_air_filtration") & air)
    tab("enable_pressure_advance", (5444, 5449), show=~bbl)
    tab("pressure_advance", (5444, 5449), show=~bbl, enable=~bbl & flag("enable_pressure_advance"))
    tab("chamber_temperatures", (5452, 5453), show=flag("support_chamber_temp_control"))
    tab("supertack_plate_temp supertack_plate_temp_initial_layer cool_plate_temp cool_plate_temp_initial_layer "
        "eng_plate_temp eng_plate_temp_initial_layer textured_plate_temp textured_plate_temp_initial_layer",
        (5455, 5457), show=bbl)
    tab("filament_adaptive_volumetric_speed", (5459, 5461),
        enable=~one("volumetric_speed_coefficients", "0 0 0 0 0 0"))
    tab("filament_prime_volume filament_prime_volume_nc", (5462, 5465),
        enable=~one("prime_volume_mode", "Saving"))
    hotend = flag("handle_hotend_as_extruder")
    multi = flag("have_multiple_extruders") | hotend
    tab("filament_tower_interface_pre_extrusion_dist filament_tower_interface_pre_extrusion_length "
        "filament_tower_interface_purge_volume filament_tower_interface_print_temp", (5468, 5472), show=multi)
    tab("filament_cooling_before_tower", (5474, 5474), show=~hotend)
    tab("filament_idle_travel_cooling_enabled", (5475, 5475), show=hotend)
    fast = flag("support_fast_purge_mode") & flag("fast_flush_selected")
    tab("filament_flush_temp", (5482, 5527), show=~fast)
    tab("filament_flush_temp_fast", (5482, 5527), show=fast)
    tab("filament_preheat_temperature_delta", (5529, 5530), show=hotend)
    tab("long_retractions_when_ec", (5529, 5531), show=bbl & multi)
    tab("retraction_distances_when_ec", (5529, 5532), show=bbl & multi & flag("long_retractions_when_ec"))
    tab("single_extruder_multi_material", (6669, 6669), enable=flag("have_multiple_extruders"))
    tab("gcode_flavor thumbnail_size printer_structure use_relative_e_distances print_in_clockwise",
        (6670, 6680), enable=~bbl)
    tab("extruder_clearance_max_radius extruder_clearance_dist_to_rod extruder_clearance_height_to_rod "
        "extruder_clearance_height_to_lid", (6685, 6687), enable=~bbl)
    tab("extruder_type", (6713, 6713), enable=~bbl)
    tab("nozzle_diameter", (6714, 6715), show=~flag("multi_nozzle_mode"), enable=~bbl | flag("is_develop_mode"))
    tab("extruder_offset", (6716, 6716), enable=~bbl | flag("is_develop_mode"))
    tab("silent_mode", (6681, 6684), enable=one("gcode_flavor", "marlin"))
    tab("wrapping_detection_gcode", (6693, 6693), show=flag("supports_wrapping_detection"))
    tab("default_ams_type", (6523, 6638), show=flag("have_supported_ams_types"))
    tab("machine_load_filament_time machine_unload_filament_time", (6638, 6640),
        show=~flag("have_supported_ams_types"))
    tab("support_chamber_temp_control use_firmware_retraction", (6675, 6676), enable=~bbl)
    tab("support_air_filtration", (6677, 6677), show=bbl & ~flag("support_cooling_filter"))
    tab("cooling_filter_enabled", (6678, 6678), show=bbl & flag("support_cooling_filter"))
    firmware = flag("use_firmware_retraction")
    retract = gt("retraction_length") | firmware
    tab("retraction_minimum_travel z_hop retract_when_changing_layer", (6722, 6735), enable=retract)
    tab("retraction_speed deretraction_speed retract_restart_extra wipe", (6722, 6742), enable=retract & ~firmware)
    tab("wipe_distance retract_before_wipe", (6722, 6768), enable=retract & flag("wipe"))
    tool = flag("have_multiple_extruders") | flag("handle_hotend_as_extruder")
    tab("retract_length_toolchange", (6770, 6775), enable=tool)
    tab("retract_restart_extra_toolchange", (6770, 6778), enable=tool & gt("retract_length_toolchange"))
    tab("long_retractions_when_cut", (6780, 6780), enable=~firmware & gt("enable_long_retraction_when_cut"))
    tab("retraction_distances_when_cut", (6781, 6781), show=flag("long_retractions_when_cut"))


process()
material_machine()


@lru_cache(maxsize=1)
def _mode_index():
    from .routes import SourceRoutes
    routes = SourceRoutes(version="02.09.02.65")
    return {key: value.get("source_mode") for key, value in routes.data["parameters"].items()}


def qualify_mode(item, settings):
    """Never promise that a field really exists just because its toggle would allow it."""
    required = _mode_index().get(item["key"])
    if required not in {"comAdvanced", "comDevelop"}:
        return
    item["source_mode"] = required
    current = settings.get("user_mode")
    if current not in ("simple", "advanced", "develop"):
        item["mode_resolved"] = False
        return
    item["mode_resolved"] = True
    if current == "simple" or (required == "comDevelop" and current != "develop"):
        item["source_toggle_before_mode"] = {k:item.get("predicted_" + k) for k in ("visible", "enabled")}
        item["predicted_visible"] = False
        item["predicted_enabled"] = None
        item["reason"] = "excluded_by_source_mode"


def predict(key, settings):
    filename, lines, show, enable = RULES[key]
    deps = {}
    source = f"src/slic3r/GUI/{filename}"
    rule = {"source": {"file": source, "lines": list(lines), "commit": COMMIT, "sha256": FILES[filename],
                       "url": f"https://github.com/bambulab/BambuStudio/blob/{COMMIT}/{source}#L{lines[0]}-L{lines[1]}"},
            "dependencies": deps, "expression": {}}
    for dimension, formula in (("enabled", enable), ("visible", show)):
        if formula is not None:
            rule["predicted_" + dimension] = formula.test(settings, deps)
            rule["expression"][dimension] = formula.describe()
    rule["reason"] = ("source_toggle_predicted" if any(rule.get("predicted_" + k) is not None
                                                      for k in ("visible", "enabled")) else "prerequisites_unknown")
    if key in {"support_speed", "support_interface_speed", "initial_layer_acceleration",
               "outer_wall_acceleration", "top_surface_acceleration", "inner_wall_acceleration",
                "sparse_infill_acceleration", "slow_down_min_speed"}:
        rule["native_caveat"] = "A1 0.4 isolated UI did not always mirror this toggle. Confirm the active variant and read back."
    if key == "raft_contact_distance":
        rule["native_caveat"] = "Use resolved project support gap in multi-nozzle mode. This is not a soluble-material test."
    if key == "filament_adaptive_volumetric_speed":
        rule["native_caveat"] = "This predicts editability only. An empty string also enables the control on Voron, without proving a valid fit."
    if key in {"enable_support_ironing", "support_interface_spacing"}:
        rule["native_caveat"] = "On the development-mode A1 fixture, accepting ironing changed sparse interface spacing to zero. Turning ironing off did not restore that spacing."
    if key in {"skeleton_infill_density","skin_infill_density","skeleton_infill_line_width","skin_infill_line_width"}:
        rule["native_caveat"] = "A change to the parent sparse infill density or width resets both corresponding children. Set explicit child values last, then re-read."
    if key in {"filament_flush_temp", "filament_flush_temp_fast"}:
        rule["native_caveat"] = "Use this tab's actual fast_flush_selected state, not the number of AMS materials."
    if key in {"wipe", "wipe_distance", "retract_before_wipe"}:
        rule["native_caveat"] = "On a firmware-retraction prompt read back both switches after the choice. Disabling firmware retraction does not undo the wipe change."
    return rule
