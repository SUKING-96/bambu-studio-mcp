"""Preset-backed variants must survive Bambu's non-dirty-to-system merge."""
import hashlib
import json
from pathlib import Path
import zipfile

import pytest

from bambu_mcp.projects import ProjectFiles


def files(tmp_path):
    definitions = {
        "layer_height": ("coFloat", "process"),
        "wall_loops": ("coInt", "process"),
        "inner_wall_speed": ("coFloats", "process"),
        "sparse_infill_speed": ("coFloats", "process"),
        "internal_solid_infill_speed": ("coFloats", "process"),
        "gap_infill_speed": ("coFloats", "process"),
        "support_speed": ("coFloats", "process"),
        "top_surface_speed": ("coFloats", "process"),
        "nozzle_temperature": ("coInts", "filament"),
        "filament_diameter": ("coFloats", "filament"),
        "filament_max_volumetric_speed": ("coFloats", "filament"),
        "nozzle_diameter": ("coFloats", "machine"),
        "retraction_length": ("coFloats", "machine"),
    }
    index = {key: {"definitions": [{"config_type": kind}], "bundled_kinds": [owner]}
             for key, (kind, owner) in definitions.items()}
    return ProjectFiles(tmp_path / "variants", index)


def project(tmp_path, patch=None, remove=()):
    settings = {
        "print_settings_id": "System process", "printer_settings_id": "System machine",
        "filament_settings_id": ["System material 1", "System material 2"],
        "filament_colour": ["#111111", "#222222"],
        "different_settings_to_system": ["top_surface_speed;legacy_process", "legacy_f1", "", "legacy_machine"],
        "layer_height": "0.2", "wall_loops": "2",
        "inner_wall_speed": ["150", "150", "150"],
        "sparse_infill_speed": ["200", "200", "200"],
        "internal_solid_infill_speed": ["200", "200", "200"],
        "gap_infill_speed": ["250", "250", "250"],
        "support_speed": ["150", "150", "150"],
        "top_surface_speed": ["60", "150", "150"],
        "nozzle_temperature": ["220", "230"],
        "filament_diameter": ["1.75", "1.75"],
        "filament_max_volumetric_speed": ["12", "21"],
        "nozzle_diameter": ["0.4"], "retraction_length": ["0.8", "0.8"],
    }
    settings.update(patch or {})
    for key in remove:
        settings.pop(key, None)
    path = tmp_path / "source.3mf"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("Metadata/project_settings.config", json.dumps(settings))
        archive.writestr("Metadata/model_settings.config", '<config><object id="1"><metadata key="wall_loops" value="2"/></object></config>')
        archive.writestr("3D/3dmodel.model", b"untouched geometry")
    return path


def saved(path):
    with zipfile.ZipFile(path) as archive:
        return json.loads(archive.read("Metadata/project_settings.config"))


def test_process_variant_marks_five_speed_vectors_without_treating_variants_as_materials(tmp_path):
    source = project(tmp_path)
    source_before = source.read_bytes()
    updates = {"inner_wall_speed": ["140", "150", "150"],
               "sparse_infill_speed": ["140", "200", "200"],
               "internal_solid_infill_speed": ["140", "200", "200"],
               "gap_infill_speed": ["140", "250", "250"],
               "support_speed": ["140", "150", "150"]}
    result = files(tmp_path).variant(source, "speeds.3mf", updates)
    data = saved(result["path"])
    assert set(data["different_settings_to_system"][0].split(";")) == {
        "top_surface_speed", "legacy_process", *updates}
    assert data["different_settings_to_system"][1:] == ["legacy_f1", "", "legacy_machine"]
    assert {key: data[key] for key in updates} == updates
    assert source.read_bytes() == source_before
    with zipfile.ZipFile(result["path"]) as archive:
        assert archive.read("3D/3dmodel.model") == b"untouched geometry"
    assert result["native_acceptance"] is False


def test_filament_edits_dirty_only_the_material_slots_that_changed(tmp_path):
    source = project(tmp_path)
    result = files(tmp_path).variant(source, "materials.3mf", {
        "nozzle_temperature": ["220", "235"], "filament_max_volumetric_speed": ["10", "21"]})
    assert saved(result["path"])["different_settings_to_system"] == [
        "top_surface_speed;legacy_process", "legacy_f1;filament_max_volumetric_speed",
        "nozzle_temperature", "legacy_machine"]


def test_machine_scalar_and_vector_shapes_share_the_machine_mask_not_process(tmp_path):
    source = project(tmp_path)
    result = files(tmp_path).variant(source, "machine.3mf", {
        "nozzle_diameter": ["0.6"], "retraction_length": ["1.0", "0.8"]})
    assert saved(result["path"])["different_settings_to_system"] == [
        "top_surface_speed;legacy_process", "legacy_f1", "",
        "legacy_machine;nozzle_diameter;retraction_length"]


@pytest.mark.parametrize("patch,remove", [({}, ("different_settings_to_system",)),
                                         ({"different_settings_to_system": ["legacy_process"]}, ())])
def test_missing_or_short_mask_is_expanded_using_the_native_material_count(tmp_path, patch, remove):
    source = project(tmp_path, patch, remove)
    result = files(tmp_path).variant(source, "expanded.3mf", {"layer_height": "0.16"})
    expected_first = "legacy_process;layer_height" if patch else "layer_height"
    assert saved(result["path"])["different_settings_to_system"] == [expected_first, "", "", ""]


def test_existing_dirty_entries_are_not_duplicated(tmp_path):
    source = project(tmp_path)
    result = files(tmp_path).variant(source, "existing.3mf", {
        "top_surface_speed": ["50", "150", "150"]})
    assert saved(result["path"])["different_settings_to_system"] == saved(source)["different_settings_to_system"]


@pytest.mark.parametrize("key,value,slots", [
    ("inner_wall_speed", ["140", "150", "150"], [0]),
    ("nozzle_diameter", ["0.4"], [3]),
    ("nozzle_temperature", ["220", "230"], [1, 2]),
])
def test_untracked_unchanged_requests_are_rejected_instead_of_falsely_claiming_persistence(tmp_path, key, value, slots):
    source = project(tmp_path, {key: value})
    adapter = files(tmp_path)
    with pytest.raises(ValueError, match="unchanged|dirty"):
        adapter.variant(source, "reapplied.3mf", {key: value})
    assert not adapter.output_root.exists()


def variant_patch():
    return {"extruder_variant_list": ["Standard,High Flow"],
            "filament_self_index": ["1", "1", "2", "2"],
            "filament_extruder_variant": ["Standard", "High Flow", "Standard", "High Flow"],
            "nozzle_temperature": ["220", "225", "230", "235"]}


def test_expanded_filament_variants_map_changed_indices_back_to_materials(tmp_path):
    source = project(tmp_path, variant_patch())
    result = files(tmp_path).variant(source, "expanded-material.3mf", {
        "nozzle_temperature": ["220", "225", "240", "235"]})
    assert saved(result["path"])["different_settings_to_system"] == [
        "top_surface_speed;legacy_process", "legacy_f1", "nozzle_temperature", "legacy_machine"]


def test_per_material_vectors_keep_their_mapping_in_multi_variant_projects(tmp_path):
    source = project(tmp_path, variant_patch())
    result = files(tmp_path).variant(source, "diameter.3mf", {"filament_diameter": ["1.8", "1.75"]})
    assert saved(result["path"])["different_settings_to_system"] == [
        "top_surface_speed;legacy_process", "legacy_f1;filament_diameter", "", "legacy_machine"]


def test_nc_ramming_time_variant_updates_only_its_material_preset(tmp_path):
    key = "filament_ramming_travel_time_nc"
    source = project(tmp_path, {**variant_patch(), key: ["0", "0", "0", "0"]})
    adapter = files(tmp_path)
    adapter.index[key] = {"definitions": [{"config_type": "coFloats"}], "bundled_kinds": ["filament"]}
    result = adapter.variant(source, "nc-ramming.3mf", {key: ["0.1", "0", "0", "0"]})
    assert saved(result["path"])["different_settings_to_system"] == [
        "top_surface_speed;legacy_process", "legacy_f1;filament_ramming_travel_time_nc", "", "legacy_machine"]


@pytest.mark.parametrize("patch,remove", [
    ({"different_settings_to_system": "layer_height"}, ()),
    ({"different_settings_to_system": ["", 1, "", ""]}, ()),
    ({"different_settings_to_system": ["", "", "", "", "extra"]}, ()),
    ({"different_settings_to_system": ['"unsupported;quoted"', "", "", ""]}, ()),
    ({"filament_colour": []}, ()),
    ({"filament_colour": "#111111"}, ()),
    ({}, ("filament_colour",)),
    ({"filament_settings_id": ["one", "two", "extra"]}, ()),
])
def test_invalid_dirty_layout_is_rejected_before_any_variant_is_created(tmp_path, patch, remove):
    source = project(tmp_path, patch, remove)
    before = hashlib.sha256(source.read_bytes()).hexdigest()
    adapter = files(tmp_path)
    validation = adapter.validate_updates(source, {"layer_height": "0.16"})
    assert validation["valid"] is False
    with pytest.raises(ValueError, match="dirty|filament|preset"):
        adapter.variant(source, "invalid.3mf", {"layer_height": "0.16"})
    assert not adapter.output_root.exists()
    assert hashlib.sha256(source.read_bytes()).hexdigest() == before


@pytest.mark.parametrize("mapping", [["1", "2", "1", "2"], ["1", "1", "1", "1"],
                                      ["1", "1", "3", "3"], ["1", "2"], [True, True, 2, 2]])
def test_ambiguous_expanded_material_mapping_is_rejected(tmp_path, mapping):
    source = project(tmp_path, {**variant_patch(), "filament_self_index": mapping})
    adapter = files(tmp_path)
    with pytest.raises(ValueError, match="filament|variant"):
        adapter.variant(source, "invalid.3mf", {"nozzle_temperature": ["221", "225", "230", "235"]})
    assert not adapter.output_root.exists()


def test_variant_sized_filament_vector_without_proven_mapping_is_rejected(tmp_path):
    source = project(tmp_path, {"nozzle_temperature": ["220", "225", "230", "235"]})
    with pytest.raises(ValueError, match="filament|variant"):
        files(tmp_path).variant(source, "invalid.3mf", {"nozzle_temperature": ["221", "225", "230", "235"]})


@pytest.mark.parametrize("kinds", [["process", "filament"], ["other"], []])
def test_unrouted_ambiguous_or_unknown_preset_ownership_is_rejected(tmp_path, kinds):
    source = project(tmp_path, {"unrouted_numeric": "1"})
    adapter = files(tmp_path)
    adapter.index["unrouted_numeric"] = {"definitions": [{"config_type": "coFloat"}], "bundled_kinds": kinds}
    with pytest.raises(ValueError, match="preset|ownership"):
        adapter.variant(source, "invalid.3mf", {"unrouted_numeric": "2"})
    assert not adapter.output_root.exists()


def test_a_shared_ui_route_is_not_disambiguated_by_profile_samples(tmp_path):
    source = project(tmp_path)
    adapter = files(tmp_path)
    adapter.routes.data["parameters"]["layer_height"]["routes"].append({"section": "filament"})
    with pytest.raises(ValueError, match="preset|ownership"):
        adapter.variant(source, "invalid.3mf", {"layer_height": "0.16"})
    assert not adapter.output_root.exists()


def test_unique_fixed_preset_route_overrides_cross_family_sample_occurrences(tmp_path):
    source = project(tmp_path, {"pre_start_fan_time": ["0", "0"]})
    adapter = files(tmp_path)
    adapter.index["pre_start_fan_time"] = {"definitions": [{"config_type": "coFloats"}],
                                          "bundled_kinds": ["filament", "process"]}
    result = adapter.variant(source, "fan.3mf", {"pre_start_fan_time": ["1", "0"]})
    assert saved(result["path"])["different_settings_to_system"] == [
        "top_surface_speed;legacy_process", "legacy_f1;pre_start_fan_time", "", "legacy_machine"]


@pytest.mark.parametrize("key,kind,old,new,slot", [
    ("apply_scarf_seam_on_circles", "coBool", "0", "1", 0),
    ("enforce_support_layers", "coInt", "0", "1", 0),
    ("mmu_segmented_region_max_width", "coFloat", "0", "1", 0),
    ("ooze_prevention", "coBool", "0", "1", 0),
    ("raft_expansion", "coFloat", "0", "1", 0),
    ("wrapping_detection_layers", "coInt", "10", "11", 3),
])
def test_fixed_canonical_owner_handles_schema_keys_without_literal_ui_or_profile_samples(tmp_path, key, kind, old, new, slot):
    source = project(tmp_path, {key: old})
    adapter = files(tmp_path)
    adapter.index[key] = {"definitions": [{"config_type": kind}], "bundled_kinds": []}
    result = adapter.variant(source, "canonical.3mf", {key: new})
    assert key in saved(result["path"])["different_settings_to_system"][slot].split(";")


@pytest.mark.parametrize("with_process_change", [False, True])
def test_native_project_options_are_saved_without_adding_them_to_preset_masks(tmp_path, with_process_change):
    source = project(tmp_path, {"flush_multiplier": ["1"]})
    adapter = files(tmp_path)
    adapter.index["flush_multiplier"] = {"definitions": [{"config_type": "coFloats"}], "bundled_kinds": []}
    updates = {"flush_multiplier": ["0.9"]}
    if with_process_change:
        updates["layer_height"] = "0.16"
    result = adapter.variant(source, "project-options.3mf", updates)
    data = saved(result["path"])
    assert data["flush_multiplier"] == ["0.9"]
    expected = ["top_surface_speed;legacy_process", "legacy_f1", "", "legacy_machine"]
    if with_process_change:
        expected[0] += ";layer_height"
    assert data["different_settings_to_system"] == expected


@pytest.mark.parametrize("key,kind,old,new,slot", [
    ("bridge_angle", "coFloat", "0", "45", 0),
    ("initial_layer_flow_ratio", "coFloat", "1", "0.98", 0),
    ("use_relative_e_distances", "coBool", "1", "0", 3),
])
def test_fixed_unique_routes_identify_keys_absent_from_bundled_profile_samples(tmp_path, key, kind, old, new, slot):
    source = project(tmp_path, {key: old})
    adapter = files(tmp_path)
    adapter.index[key] = {"definitions": [{"config_type": kind}], "bundled_kinds": []}
    result = adapter.variant(source, "routed.3mf", {key: new})
    assert key in saved(result["path"])["different_settings_to_system"][slot].split(";")


@pytest.mark.parametrize("key,kind,old,new", [
    ("unrouted_global_numeric", "coFloat", "1", "2"),
    ("first_layer_sequence_choice", "coEnum", "Auto", "Customize"),
])
def test_unknown_owner_and_project_only_ui_fields_are_not_marked_as_process(tmp_path, key, kind, old, new):
    source = project(tmp_path, {key: old})
    adapter = files(tmp_path)
    adapter.index[key] = {"definitions": [{"config_type": kind}], "bundled_kinds": []}
    with pytest.raises(ValueError, match="preset|ownership"):
        adapter.variant(source, "unowned.3mf", {key: new})
    assert not adapter.output_root.exists()


def test_one_variant_per_material_uses_native_missing_index_fallback(tmp_path):
    source = project(tmp_path, {"extruder_variant_list": ["Standard"],
                                "filament_extruder_variant": ["Standard", "Standard"]})
    result = files(tmp_path).variant(source, "legacy-variant.3mf", {"nozzle_temperature": ["225", "230"]})
    assert saved(result["path"])["different_settings_to_system"] == [
        "top_surface_speed;legacy_process", "legacy_f1;nozzle_temperature", "", "legacy_machine"]


def test_short_material_id_list_does_not_change_native_colour_based_slot_count(tmp_path):
    source = project(tmp_path, {"filament_settings_id": ["only first material named"]})
    result = files(tmp_path).variant(source, "short-identities.3mf", {"nozzle_diameter": ["0.6"]})
    assert saved(result["path"])["different_settings_to_system"] == [
        "top_surface_speed;legacy_process", "legacy_f1", "", "legacy_machine;nozzle_diameter"]


def test_local_object_variant_does_not_touch_global_dirty_metadata(tmp_path):
    source = project(tmp_path)
    result = files(tmp_path).variant(source, "object.3mf", {"wall_loops": "3"}, scope="object", object_id="1")
    with zipfile.ZipFile(source) as before, zipfile.ZipFile(result["path"]) as after:
        assert before.read("Metadata/project_settings.config") == after.read("Metadata/project_settings.config")
        assert b'key="wall_loops" value="3"' in after.read("Metadata/model_settings.config")


def test_metadata_only_legacy_record_does_not_require_a_native_preset_layout(tmp_path):
    source = project(tmp_path, remove=("print_settings_id", "printer_settings_id", "filament_colour",
                                       "different_settings_to_system"))
    adapter = ProjectFiles(tmp_path / "variants", {"layer_height": {"definitions": [{"config_type": "coFloat"}]}})
    result = adapter.variant(source, "metadata.3mf", {"layer_height": "0.16"})
    assert saved(result["path"])["layer_height"] == "0.16"
    assert "different_settings_to_system" not in saved(result["path"])
    assert result["native_acceptance"] is False
