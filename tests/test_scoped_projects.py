"""Saved scopes and project differences must remain distinct from live slicing."""
import json
from pathlib import Path
import zipfile
import pytest
from bambu_mcp.projects import ProjectFiles


@pytest.fixture
def project(tmp_path):
    index = {"wall_loops":{"definitions":[{"config_type":"coInt"}]},
             "layer_height":{"definitions":[{"config_type":"coFloat"}]},
             "seam_position":{"definitions":[{"config_type":"coEnum"}]},
             "outer_wall_speed":{"definitions":[{"config_type":"coFloatsNullable"}]},
             "nozzle_temperature":{"definitions":[{"config_type":"coInts"}]}}
    source = tmp_path / "original.3mf"
    with zipfile.ZipFile(source, "w") as z:
        z.writestr("Metadata/project_settings.config", json.dumps({"wall_loops":"2","layer_height":"0.2","seam_position":"aligned","outer_wall_speed":["200"],"nozzle_temperature":["220"]}))
        z.writestr("Metadata/model_settings.config", '<config><object id="2"><metadata key="wall_loops" value="4"/><part id="1"><metadata key="wall_loops" value="6"/><metadata key="name" value="keep"/></part></object></config>')
        z.writestr("3D/3dmodel.model", "mesh original")
    return ProjectFiles(tmp_path / "variants", index), source


def test_saved_effective_values_keep_each_origin_and_override_precedence(project):
    files, source = project
    result = files.effective(source, object_id="2", part_id="1", keys=["wall_loops","layer_height"])
    assert result["settings"] == {"wall_loops":"6","layer_height":"0.2"}
    assert result["origins"]["wall_loops"]["scope"] == "part"
    assert result["origins"]["layer_height"]["scope"] == "global"
    assert result["final_slice_effective_values_verified"] is False


def test_object_variant_changes_only_the_requested_scope(project):
    files, source = project
    before = source.read_bytes()
    result = files.variant(source, "object.3mf", {"wall_loops":"5"}, scope="object", object_id="2")
    assert source.read_bytes() == before
    assert files.effective(result["path"], object_id="2", keys=["wall_loops"])["settings"]["wall_loops"] == "5"
    assert files.effective(result["path"], object_id="2", part_id="1", keys=["wall_loops"])["settings"]["wall_loops"] == "6"
    delta = files.compare(source, result["path"])
    assert delta["geometry_unchanged"] is True
    assert delta["changes"] == [{"scope":"object","object_id":"2","part_id":None,"key":"wall_loops","before":"4","after":"5","before_present":True,"after_present":True}]


def test_part_variant_is_supported_but_object_only_layer_height_is_rejected(project):
    files, source = project
    result = files.variant(source, "part.3mf", {"wall_loops":"7"}, scope="part", object_id="2", part_id="1")
    assert files.effective(result["path"], object_id="2", part_id="1", keys=["wall_loops"])["settings"]["wall_loops"] == "7"
    with pytest.raises(ValueError, match="scope"):
        files.variant(source, "bad.3mf", {"layer_height":"0.12"}, scope="part", object_id="2", part_id="1")
    assert not (files.output_root / "bad.3mf").exists()


def test_machine_and_material_parameters_cannot_be_written_as_object_overrides(project):
    files, source = project
    with pytest.raises(ValueError, match="scope"):
        files.variant(source, "bad.3mf", {"nozzle_temperature":["230"]}, scope="object", object_id="2")


def test_validation_is_read_only_and_warns_about_existing_local_overrides(project):
    files, source = project
    result = files.validate_updates(source, {"wall_loops":"3"})
    assert result["valid"]
    assert any("override" in str(w).lower() for w in result["warnings"])
    assert not files.output_root.exists()


def test_invalid_enum_is_rejected_using_literal_source_choices(project):
    files, source = project
    result = files.validate_updates(source, {"seam_position":"invented"})
    assert not result["valid"]
    assert "enum" in str(result["errors"]).lower()
    assert files.validate_updates(source, {"seam_position":"random"})["valid"]


def test_nullable_numeric_vectors_are_validated_without_becoming_strings(project):
    files, source = project
    assert files.validate_updates(source, {"outer_wall_speed":["150"]})["valid"]
    assert not files.validate_updates(source, {"outer_wall_speed":["NaN"]})["valid"]


def test_unknown_or_ambiguous_object_is_not_automatically_chosen(project):
    files, source = project
    with pytest.raises(ValueError, match="object"):
        files.effective(source, object_id="99", keys=["wall_loops"])
    with pytest.raises(ValueError, match="object"):
        files.variant(source, "bad.3mf", {"wall_loops":"5"}, scope="object")


def test_height_ranges_are_reported_as_unresolved_not_flattened(project):
    files, source = project
    with zipfile.ZipFile(source, "a") as z: z.writestr("Metadata/layer_config_ranges.xml", '<objects><object id="2"/></objects>')
    result = files.effective(source, object_id="2", keys=["layer_height"])
    assert result["unresolved_scopes"]
    assert result["final_slice_effective_values_verified"] is False


def test_geometry_change_is_detected_independently_from_settings(project, tmp_path):
    files, source = project
    target = tmp_path / "changed.3mf"
    with zipfile.ZipFile(source) as z: entries = {n:z.read(n) for n in z.namelist()}
    entries["3D/3dmodel.model"] = b"different mesh"
    with zipfile.ZipFile(target, "w") as z:
        for n,v in entries.items(): z.writestr(n,v)
    result = files.compare(source,target)
    assert result["changes"] == []
    assert not result["geometry_unchanged"]


def test_modifier_scope_cannot_silently_write_a_normal_part(project):
    files, source = project
    with pytest.raises(ValueError, match="modifier"):
        files.variant(source, "wrong.3mf", {"wall_loops":"5"}, scope="modifier", object_id="2", part_id="1")
    assert not files.output_root.exists()


def test_local_change_reports_inherited_object_value_not_global(project):
    files, source = project
    # Remove the part override, retaining the object's wall_loops=4.
    with zipfile.ZipFile(source) as z: entries = {n:z.read(n) for n in z.namelist()}
    entries["Metadata/model_settings.config"] = b'<config><object id="2"><metadata key="wall_loops" value="4"/><part id="1" subtype="normal_part"/></object></config>'
    with zipfile.ZipFile(source,"w") as z:
        for n,v in entries.items(): z.writestr(n,v)
    result = files.validate_updates(source,{"wall_loops":"7"},scope="part",object_id="2",part_id="1")
    assert result["valid"]
    assert result["changes"][0]["before"] == "4"


def test_structure_returns_explicit_ids_and_plate_membership(project):
    files, source = project
    result = files.structure(source)
    assert result["objects"][0]["object_id"] == "2"
    assert result["objects"][0]["parts"][0]["part_id"] == "1"
    assert result["live_selection_verified"] is False


def changed_project(source, target, updates):
    with zipfile.ZipFile(source) as archive:
        entries = {n: archive.read(n) for n in archive.namelist()}
    for name, value in updates.items():
        if value is None:
            entries.pop(name, None)
        else:
            entries[name] = value
    with zipfile.ZipFile(target, 'w') as archive:
        for name, value in entries.items():
            archive.writestr(name, value)
    return target


@pytest.mark.parametrize('xml', [
    '<config><object id="2"><metadata key="wall_loops" value="4"/><part id="1" subtype="modifier_part"><metadata key="wall_loops" value="6"/><metadata key="name" value="keep"/></part></object></config>',
    '<config><object id="2"><metadata key="wall_loops" value="4"/><part id="1"><metadata key="wall_loops" value="6"/><metadata key="name" value="keep"/></part><part id="9"/></object></config>',
    '<config><object id="2"><metadata key="wall_loops" value="4"/><part id="1"><metadata key="wall_loops" value="6"/><metadata key="name" value="keep"/></part></object><object id="9"/></config>',
    '<config><object id="2"><metadata key="wall_loops" value="4"/><part id="1"><metadata key="wall_loops" value="6"/><metadata key="name" value="keep"/></part></object><plate><metadata key="plater_id" value="1"/><model_instance><metadata key="object_id" value="2"/></model_instance></plate></config>',
])
def test_compare_detects_structure_even_without_parameter_or_geometry_delta(project, tmp_path, xml):
    files, source = project
    target = changed_project(source, tmp_path / 'structure.3mf', {'Metadata/model_settings.config': xml})
    delta = files.compare(source, target)
    assert delta['change_count'] >= 1
    assert any(c['scope'] == 'structure' for c in delta['changes'])
    assert delta['geometry_unchanged'] is True


@pytest.mark.parametrize('member', ['Metadata/layer_config_ranges.xml', 'Metadata/layer_heights_profile.txt'])
def test_compare_special_member_add_change_delete_are_configuration_changes(project, tmp_path, member):
    files, source = project
    added = changed_project(source, tmp_path / 'added.3mf', {member: b'first'})
    edited = changed_project(added, tmp_path / 'edited.3mf', {member: b'second'})
    for left, right, present in [(source, added, (False, True)), (added, edited, (True, True)), (edited, source, (True, False))]:
        delta = files.compare(left, right)
        assert delta['change_count'] == 1
        record = delta['changes'][0]
        assert record['scope'] == 'special_file'
        assert (record['before_present'], record['after_present']) == present
        assert delta['geometry_unchanged'] is True


@pytest.mark.parametrize('before_xml,after_xml',[
    ('<config><object id="2"><part id="1" subtype="normal_part"/></object></config>', '<config><object id="2"><part id="1" subtype="modifier_part"/></object></config>'),
    ('<config><object id="2"/></config>', '<config/>'),
    ('<config><object id="2"><part id="1"/></object></config>', '<config><object id="2"/></config>'),
    ('<config><plate><model_instance><metadata key="object_id" value="2"/></model_instance></plate></config>', '<config><plate><model_instance><metadata key="object_id" value="3"/></model_instance></plate></config>'),
    ('<config><object id="2" custom="first"/></config>', '<config><object id="2" custom="second"/></config>'),
])
def test_structure_detects_type_deletion_membership_and_nonmetadata_attributes(project,tmp_path,before_xml,after_xml):
    files,source=project
    before=changed_project(source,tmp_path/'before.3mf',{'Metadata/model_settings.config':before_xml})
    after=changed_project(source,tmp_path/'after.3mf',{'Metadata/model_settings.config':after_xml})
    delta=files.compare(before,after)
    assert delta['change_count']==1
    assert delta['changes'][0]['scope']=='structure'
    assert delta['geometry_unchanged'] is True


def test_new_local_metadata_does_not_create_spurious_structure_delta(project,tmp_path):
    files,source=project
    target=changed_project(source,tmp_path/'new-parameter.3mf',{'Metadata/model_settings.config':'<config><object id="2"><metadata key="wall_loops" value="4"/><metadata key="layer_height" value="0.12"/><part id="1"><metadata key="wall_loops" value="6"/><metadata key="name" value="keep"/></part></object></config>'})
    delta=files.compare(source,target)
    assert delta['change_count']==1
    assert delta['changes'][0]['key']=='layer_height'
    assert delta['changes'][0]['scope']=='object'


def test_structure_summaries_do_not_echo_large_xml(project,tmp_path):
    files,source=project
    target=changed_project(source,tmp_path/'big-structure.3mf',{'Metadata/model_settings.config':'<config><custom value="'+('x'*10000)+'"/></config>'})
    delta=files.compare(source,target)
    change=next(c for c in delta['changes'] if c['scope']=='structure')
    assert change['after']['value_omitted'] is True
    assert len(json.dumps(delta))<4000
