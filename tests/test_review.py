"""File-backed workflow checks must not certify unattended printing."""
import json
from pathlib import Path
import xml.etree.ElementTree as ET
import zipfile
import pytest
from bambu_mcp.projects import ProjectFiles
from test_slices import archive, gcode


@pytest.fixture
def workflow(tmp_path):
    source=tmp_path/'base.3mf'
    with zipfile.ZipFile(source,'w') as z:
        z.writestr('Metadata/project_settings.config',json.dumps({'layer_height':'0.2','printer_model':'Bambu Lab A1','nozzle_diameter':['0.4'],'curr_bed_type':'Textured PEI Plate','filament_settings_id':['Bambu PLA Basic']}))
        z.writestr('3D/3dmodel.model','unchanged mesh')
    files=ProjectFiles(tmp_path/'variants',{'layer_height':{'definitions':[{'config_type':'coFloat'}]}})
    target=files.variant(source,'changed.3mf',{'layer_height':'0.16'})['path']
    sliced=archive(tmp_path/'sliced.3mf')
    return files,source,target,sliced


def review(workflow, **kwargs):
    from bambu_mcp.review import review_workflow
    files,source,target,sliced=workflow
    return review_workflow(files,str(source),str(target),str(sliced),{'layer_height':'0.16'},**kwargs)


def test_matching_requested_value_and_geometry_are_reported_with_unknown_device_state(workflow):
    report=review(workflow)
    assert report['checks']['saved_requested_values_match'] is True
    assert report['checks']['geometry_unchanged'] is True
    assert report['checks']['slice_requested_values_match'] is True
    assert report['missing_context']
    assert report['print_ready'] is False
    assert report['physical_verified'] is False


def test_wrong_saved_value_is_not_hidden_by_matching_slice(workflow):
    files,source,target,sliced=workflow
    result=review((files,source,source,sliced))
    assert result['checks']['saved_requested_values_match'] is False


def test_unrecognized_toolpath_and_warnings_are_preserved(workflow,tmp_path):
    files,source,target,_=workflow
    report=review((files,source,target,source))
    assert report['checks']['slice_has_toolpath'] is False
    assert review(workflow)['slice']['plates'][0]['warnings']


def test_geometry_changes_are_reported_separately_from_parameter_values(workflow):
    files,source,target,sliced=workflow
    with zipfile.ZipFile(target) as z: entries={n:z.read(n) for n in z.namelist()}
    entries['3D/3dmodel.model']=b'other geometry'
    with zipfile.ZipFile(target,'w') as z:
        for n,v in entries.items(): z.writestr(n,v)
    assert review(workflow)['checks']['geometry_unchanged'] is False


def test_declared_machine_mismatch_is_visible(workflow):
    report=review(workflow,context={'printer_model':'Bambu Lab P2S','nozzle_diameter':0.4})
    assert 'printer_model' in report['context_mismatches']
    assert report['print_ready'] is False


def test_numeric_representation_can_match_but_scope_still_must_match(workflow):
    from bambu_mcp.review import equivalent
    assert equivalent(['0.40'],0.4)
    assert not equivalent(['0.4','0.6'],0.4)
    assert not equivalent('aligned','random')
    assert not equivalent('NaN','nan')


def test_unrequested_setting_changes_require_review(workflow):
    files,source,target,sliced=workflow
    with zipfile.ZipFile(target) as z: entries={n:z.read(n) for n in z.namelist()}
    settings=json.loads(entries['Metadata/project_settings.config'])
    settings['printer_model']='Bambu Lab P2S'
    entries['Metadata/project_settings.config']=json.dumps(settings).encode()
    with zipfile.ZipFile(target,'w') as z:
        for n,v in entries.items(): z.writestr(n,v)
    assert any(c['key']=='printer_model' for c in review(workflow)['unexpected_changes'])


def test_a_reported_occupied_plate_is_not_lost_in_context(workflow):
    report=review(workflow,context={'plate_clear':False})
    assert 'plate_reported_not_clear' in report['issues']


def test_corrupt_slice_integrity_is_visible_in_workflow_checks(workflow,tmp_path):
    files,source,target,_=workflow
    sliced=archive(tmp_path/'bad-slice.3mf',bad_md5=True)
    assert review((files,source,target,sliced))['checks']['slice_integrity_checks_pass'] is False


def test_slice_replaced_after_inspection_rejects_the_whole_report(workflow,monkeypatch):
    import bambu_mcp.review as module
    files,source,target,sliced=workflow
    original_inspect=module.inspect_slice

    def replace_after_inspection(path,**kwargs):
        report=original_inspect(path,**kwargs)
        # A new valid export has the same requested settings but different layer evidence.
        archive(sliced,declared=99)
        return report

    monkeypatch.setattr(module,'inspect_slice',replace_after_inspection)
    with pytest.raises(ValueError,match='slice changed.*re-read'):
        review(workflow)


@pytest.mark.parametrize('stage',['effective','context'])
def test_slice_replaced_after_later_reads_rejects_the_whole_report(workflow,monkeypatch,stage):
    files,source,target,sliced=workflow
    original_read=getattr(files,stage if stage=='effective' else 'inspect')

    def replace_after_read(path,*args,**kwargs):
        result=original_read(path,*args,**kwargs)
        if stage=='context' or Path(path).resolve()==sliced.resolve():
            archive(sliced,declared=99)
        return result

    monkeypatch.setattr(files,stage if stage=='effective' else 'inspect',replace_after_read)
    with pytest.raises(ValueError,match='slice changed.*re-read'):
        review(workflow)


def test_standalone_gcode_keeps_requested_values_unknown(workflow,tmp_path):
    files,source,target,_=workflow
    sliced=tmp_path/'standalone.gcode'
    sliced.write_bytes(gcode())
    report=review((files,source,target,sliced))
    assert report['checks']['slice_has_toolpath'] is True
    assert report['checks']['slice_requested_values_match'] is None
    assert report['slice_missing_requested_keys']==['layer_height']
    assert 'slice_requested_values_unavailable' in report['issues']
    assert report['print_ready'] is False
    assert report['slice_sha256']==files._hash(sliced)


def test_standalone_gcode_replacement_is_rejected_without_3mf_validation(workflow,tmp_path,monkeypatch):
    files,source,target,_=workflow
    sliced=tmp_path/'standalone.gcode'
    sliced.write_bytes(gcode())
    original_inspect=files.inspect

    def replace_after_context(*args,**kwargs):
        result=original_inspect(*args,**kwargs)
        sliced.write_bytes(gcode(declared=99))
        return result

    monkeypatch.setattr(files,'inspect',replace_after_context)
    with pytest.raises(ValueError,match='slice changed.*re-read'):
        review((files,source,target,sliced))


def slice_link(path,target):
    try:
        path.symlink_to(target)
    except OSError as exc:
        pytest.skip('filesystem symlink unavailable: '+str(exc))
    return path


@pytest.mark.parametrize('alias_suffix',['.3mf','.gcode'])
def test_slice_settings_follow_canonical_3mf_path(workflow,tmp_path,alias_suffix):
    files,source,target,sliced=workflow
    linked=slice_link(tmp_path/('alias'+alias_suffix),sliced)
    report=review((files,source,target,linked))
    assert report['slice']['path']==str(sliced.resolve())
    assert report['checks']['slice_requested_values_match'] is True
    assert report['slice_sha256']==files._hash(sliced)
    assert report['print_ready'] is False


def test_3mf_alias_of_raw_gcode_preserves_unknown_values(workflow,tmp_path):
    files,source,target,_=workflow
    sliced=tmp_path/'standalone.gcode'
    sliced.write_bytes(gcode())
    linked=slice_link(tmp_path/'alias.3mf',sliced)
    report=review((files,source,target,linked))
    assert report['slice']['path']==str(sliced.resolve())
    assert report['checks']['slice_requested_values_match'] is None
    assert report['print_ready'] is False


def test_slice_link_retargeted_after_inspection_is_rejected(workflow,tmp_path,monkeypatch):
    import bambu_mcp.review as module
    files,source,target,sliced=workflow
    replacement=archive(tmp_path/'replacement.3mf')
    linked=slice_link(tmp_path/'alias.3mf',sliced)
    original_inspect=module.inspect_slice

    def retarget_after_inspection(path,**kwargs):
        result=original_inspect(path,**kwargs)
        linked.unlink()
        linked.symlink_to(replacement)
        return result

    monkeypatch.setattr(module,'inspect_slice',retarget_after_inspection)
    with pytest.raises(ValueError,match='slice changed.*re-read'):
        review((files,source,target,linked))


def canonical_slice_alias(tmp_path,target,monkeypatch):
    # Exercise real parsers even on Windows hosts without symlink privileges.
    alias=tmp_path/'resolved-alias.gcode'
    alias.write_bytes(target.read_bytes())
    route={'target':target}
    original_resolve=Path.resolve

    def resolve(path,*args,**kwargs):
        return original_resolve(route['target'],*args,**kwargs) if path==alias else original_resolve(path,*args,**kwargs)

    monkeypatch.setattr(Path,'resolve',resolve)
    return alias,route


def test_resolved_slice_type_drives_saved_settings_reads(workflow,tmp_path,monkeypatch):
    files,source,target,sliced=workflow
    alias,_=canonical_slice_alias(tmp_path,sliced,monkeypatch)
    report=review((files,source,target,alias))
    assert report['slice']['path']==str(sliced.resolve())
    assert report['checks']['slice_requested_values_match'] is True
    assert report['slice_missing_requested_keys']==[]


def test_canonical_target_change_rejects_even_identical_export_bytes(workflow,tmp_path,monkeypatch):
    import bambu_mcp.review as module
    files,source,target,sliced=workflow
    replacement=tmp_path/'same-export.3mf'
    replacement.write_bytes(sliced.read_bytes())
    alias,route=canonical_slice_alias(tmp_path,sliced,monkeypatch)
    original_inspect=module.inspect_slice

    def change_target_after_inspection(path,**kwargs):
        result=original_inspect(path,**kwargs)
        route['target']=replacement
        return result

    monkeypatch.setattr(module,'inspect_slice',change_target_after_inspection)
    with pytest.raises(ValueError,match='slice changed.*re-read'):
        review((files,source,target,alias))


@pytest.fixture
def object_workflow(tmp_path):
    source=tmp_path/'object-base.3mf'
    with zipfile.ZipFile(source,'w') as z:
        z.writestr('Metadata/project_settings.config',json.dumps({'wall_loops':'2','layer_height':'0.16'}))
        z.writestr('Metadata/model_settings.config','<config><object id="2"><part id="1" subtype="normal_part"/></object></config>')
        z.writestr('3D/3dmodel.model','unchanged mesh')
    files=ProjectFiles(tmp_path/'variants',{'wall_loops':{'definitions':[{'config_type':'coInt'}]}})
    target=files.variant(source,'object-wall3.3mf',{'wall_loops':'3'},scope='object',object_id='2')['path']
    return files,source,target,archive(tmp_path/'object-slice.3mf')


def slice_scope_metadata(path,xml,global_wall='2'):
    with zipfile.ZipFile(path) as z: entries={n:z.read(n) for n in z.namelist()}
    settings=json.loads(entries['Metadata/project_settings.config'])
    settings['wall_loops']=global_wall
    entries['Metadata/project_settings.config']=json.dumps(settings).encode()
    if xml is not None: entries['Metadata/model_settings.config']=xml.encode()
    with zipfile.ZipFile(path,'w') as z:
        for name,value in entries.items(): z.writestr(name,value)


def review_object(workflow,**kwargs):
    from bambu_mcp.review import review_workflow
    files,source,target,sliced=workflow
    return review_workflow(files,str(source),str(target),str(sliced),{'wall_loops':'3'},
                           scope='part' if kwargs.get('part_id') else 'object',object_id='2',**kwargs)


@pytest.mark.parametrize('global_wall',['2','3'])
@pytest.mark.parametrize('xml',[None,'<config><plate/></config>','<config><object id="9"/></config>'])
def test_slice_without_requested_object_keeps_scoped_values_unknown(object_workflow,xml,global_wall):
    files,source,target,sliced=object_workflow
    slice_scope_metadata(sliced,xml,global_wall)
    report=review_object(object_workflow)
    assert report['checks']['saved_requested_values_match'] is True
    assert report['checks']['saved_requested_scopes_match'] is True
    assert report['checks']['slice_requested_values_match'] is None
    assert report['slice_missing_requested_keys']==['wall_loops']
    assert 'slice_requested_values_unavailable' in report['issues']
    assert report['print_ready'] is False


@pytest.mark.parametrize('xml',['<config><object id="2"/></config>',
                               '<config><object id="2"><part id="9"/></object></config>'])
def test_slice_without_requested_part_does_not_use_object_or_global_values(object_workflow,xml):
    files,source,_,sliced=object_workflow
    target=files.variant(source,'part-wall3.3mf',{'wall_loops':'3'},scope='part',object_id='2',part_id='1')['path']
    slice_scope_metadata(sliced,xml,'3')
    report=review_object((files,source,target,sliced),part_id='1')
    assert report['checks']['slice_requested_values_match'] is None
    assert report['slice_missing_requested_keys']==['wall_loops']
    assert 'slice_requested_values_unavailable' in report['issues']


@pytest.mark.parametrize('xml',[
    '<config><object id="2"/><object id="2"/></config>',
    '<config><object id="2"><part id="1"/><part id="1"/></object></config>',
    '<config><object id="2">',
])
def test_corrupt_slice_scope_structure_is_rejected_instead_of_unknown(object_workflow,xml):
    slice_scope_metadata(object_workflow[3],xml)
    with pytest.raises((ValueError,ET.ParseError)):
        review_object(object_workflow)


def test_available_slice_object_scope_retains_the_effective_override(object_workflow):
    slice_scope_metadata(object_workflow[3],'<config><object id="2"><metadata key="wall_loops" value="3"/></object></config>')
    report=review_object(object_workflow)
    assert report['checks']['slice_requested_values_match'] is True
    assert report['slice_missing_requested_keys']==[]
    assert report['print_ready'] is False


def test_slice_object_after_structure_page_limit_is_still_compared(object_workflow):
    other_objects=''.join(f'<object id="{number}"/>' for number in range(100,300))
    xml='<config>'+other_objects+'<object id="2"><metadata key="wall_loops" value="3"/></object></config>'
    slice_scope_metadata(object_workflow[3],xml)
    report=review_object(object_workflow)
    assert report['checks']['slice_requested_values_match'] is True
    assert report['slice_missing_requested_keys']==[]
    assert 'slice_requested_values_unavailable' not in report['issues']


def test_slice_part_after_structure_page_limit_is_still_compared(object_workflow):
    files,source,_,sliced=object_workflow
    target=files.variant(source,'part201-wall3.3mf',{'wall_loops':'3'},scope='part',object_id='2',part_id='1')['path']
    other_parts=''.join(f'<part id="{number}"/>' for number in range(100,300))
    xml='<config><object id="2">'+other_parts+'<part id="1"><metadata key="wall_loops" value="3"/></part></object></config>'
    slice_scope_metadata(sliced,xml)
    report=review_object((files,source,target,sliced),part_id='1')
    assert report['checks']['slice_requested_values_match'] is True
    assert report['slice_missing_requested_keys']==[]
    assert 'slice_requested_values_unavailable' not in report['issues']


@pytest.mark.parametrize('xml',[None,'<config/>'])
def test_missing_caller_object_id_is_invalid_even_if_scope_tree_is_absent(xml):
    from bambu_mcp.saved import SavedProject
    root=ET.fromstring(xml) if xml is not None else None
    with pytest.raises(ValueError) as caught:
        SavedProject.target(root,None)
    assert type(caught.value) is ValueError
