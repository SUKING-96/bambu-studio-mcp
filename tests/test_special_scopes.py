"""Special saved scopes are candidate evidence, never resource-ID binding."""
import json
import zipfile
import pytest
from test_scoped_projects import project, changed_project

RANGES = 'Metadata/layer_config_ranges.xml'
PROFILE = 'Metadata/layer_heights_profile.txt'


def special(files, source, scope):
    return files.structure(source)['special_scopes'][scope]


def test_candidates_keep_raw_known_unknown_values_and_unverified_model_index(project, tmp_path):
    files, source = project
    target = changed_project(source, tmp_path / 'special.3mf', {
        RANGES: '<objects><object id="1"><range min_z="0" max_z="10"><option opt_key="layer_height">0.12</option><option opt_key="future_key">raw</option></range></object></objects>',
        PROFILE: 'object_id=1|0.000000;0.200000;10.000000;0.120000;20.000000;0.200000\n'})
    before = target.read_bytes()
    result = files.structure(target)
    ranges = result['special_scopes']['height_range']
    obj = ranges['objects'][0]
    assert obj['model_object_index'] == 1
    assert obj['object_id'] is None
    assert obj['object_binding_verified'] is False
    assert obj['ranges'][0]['min_z'] == 0
    assert obj['ranges'][0]['options'] == [
        {'key':'layer_height','raw_value':'0.12','known_parameter':True},
        {'key':'future_key','raw_value':'raw','known_parameter':False}]
    assert ranges['option_count'] == 2
    curve = result['special_scopes']['variable_layer_height']['objects'][0]
    assert curve['point_count'] == 3
    assert curve['points'][1] == {'z':10.0,'height':0.12,'raw_z':'10.000000','raw_height':'0.120000'}
    assert curve['native_import_shape_compatible'] is True
    effective = files.effective(target, object_id='2', keys=['layer_height'])
    assert effective['special_scopes'] == result['special_scopes']
    assert effective['settings']['layer_height'] == '0.2'
    assert set(effective['unresolved_scopes']) == {'height_range','variable_layer_height'}
    assert effective['final_slice_effective_values_verified'] is False
    assert target.read_bytes() == before


def test_two_profile_pairs_are_preserved_with_import_export_warning_and_duplicate_z_allowed(project, tmp_path):
    files, source = project
    target = changed_project(source, tmp_path / 'pairs.3mf', {PROFILE:'object_id=1|0;0.2;0;0.12'})
    curve = special(files,target,'variable_layer_height')['objects'][0]
    assert curve['point_count'] == 2
    assert curve['native_import_shape_compatible'] is False
    assert curve['warnings']
    assert curve['points'][1]['z'] == 0


@pytest.mark.parametrize('xml', [
    '<objects><object><range min_z="0" max_z="10"/></object></objects>',
    '<objects><object id="1"/><object id="1"/></objects>',
    '<objects><object id="0"/></objects>',
    '<objects><object id="1"><range max_z="10"/></object></objects>',
    '<objects><object id="1"><range min_z="NaN" max_z="10"/></object></objects>',
    '<objects><object id="1"><range min_z="0" max_z="inf"/></object></objects>',
    '<objects><object id="1"><range min_z="0" max_z="10"><option>0.1</option></range></object></objects>',
    '<objects><object id="1"><range min_z="0" max_z="10"><option opt_key="x">1</option><option opt_key="x">2</option></range></object></objects>',
    '<objects><object id="1"><range min_z="0" max_z="10"/><range min_z="0.0" max_z="10.0"/></object></objects>',
    '<objects>', '<wrong/>'])
def test_invalid_range_candidates_are_rejected_without_native_normalization(project,tmp_path,xml):
    files, source = project
    target = changed_project(source,tmp_path/'bad.3mf',{RANGES:xml})
    with pytest.raises(ValueError,match='height_range'):
        files.structure(target)


@pytest.mark.parametrize('text', [
    'object_id=1|0;0.2;1', 'object_id=1|0;0.2', 'object_id=0|0;.2;1;.2;2;.2',
    'object_id=1|0;.2;1;NaN;2;.2','object_id=1|0;.2;1;inf;2;.2',
    'object_id=1|0;.2;1;;2;.2','object_id=one|0;.2;1;.2;2;.2',
    'object_id=1|0;.2;1;.2;2;.2\nobject_id=1|0;.2;1;.2;2;.2',
    '1|0;.2;1;.2;2;.2','object_id=1|0;.2;1;.2;2;.2|extra'])
def test_invalid_profiles_rejected_as_candidate_parse_errors(project,tmp_path,text):
    files, source = project
    target=changed_project(source,tmp_path/'bad.3mf',{PROFILE:text})
    with pytest.raises(ValueError,match='variable_layer_height'):
        files.structure(target)


def test_special_output_has_counts_limits_and_value_omission(project,tmp_path):
    files, source=project
    objects=''.join(f'<object id="{i}"><range min_z="0" max_z="10"><option opt_key="future">'+('x'*3000)+'</option></range></object>' for i in range(1,202))
    curve='object_id=1|'+';'.join(f'{i};0.2' for i in range(202))
    target=changed_project(source,tmp_path/'large.3mf',{RANGES:'<objects>'+objects+'</objects>',PROFILE:curve})
    ranges=special(files,target,'height_range')
    assert ranges['object_count']==201 and len(ranges['objects'])==200
    assert ranges['truncated'] is True
    raw=ranges['objects'][0]['ranges'][0]['options'][0]['raw_value']
    assert raw['value_omitted'] is True and raw['bytes']==3000
    profiles=special(files,target,'variable_layer_height')
    assert profiles['point_count']==202
    assert len(profiles['objects'][0]['points'])==200
    assert profiles['truncated'] is True
    assert len(json.dumps(files.structure(target))) < 300000


@pytest.mark.parametrize('member',[RANGES,PROFILE])
def test_special_files_share_existing_metadata_read_limit(project,tmp_path,member):
    files,source=project
    target=changed_project(source,tmp_path/'oversize.3mf',{member:b'x'*(8*1024*1024+1)})
    with pytest.raises(ValueError,match='8 MiB'):
        files.structure(target)


def test_omitted_raw_candidate_marks_aggregate_truncated(project,tmp_path):
    files,source=project
    target=changed_project(source,tmp_path/'omitted.3mf',{RANGES:'<objects><object id="1"><range min_z="0" max_z="1"><option opt_key="x">'+('x'*2049)+'</option></range></object></objects>'})
    result=special(files,target,'height_range')
    assert result['truncated'] is True
    assert result['objects'][0]['ranges'][0]['truncated'] is True


def test_special_and_structure_changes_flow_into_existing_workflow_unexpected_check(project,tmp_path):
    from bambu_mcp.review import review_workflow
    from test_slices import archive
    files,source=project
    target=files.variant(source,'requested.3mf',{'layer_height':'0.16'})['path']
    target=changed_project(target,tmp_path/'extra.3mf',{
        RANGES:'<objects><object id="1"><range min_z="0" max_z="10"><option opt_key="layer_height">0.12</option></range></object></objects>',
        'Metadata/model_settings.config':'<config><object id="2"><metadata key="wall_loops" value="4"/><part id="1" subtype="modifier_part"><metadata key="wall_loops" value="6"/><metadata key="name" value="keep"/></part></object></config>'})
    sliced=archive(tmp_path/'slice.3mf')
    report=review_workflow(files,str(source),str(target),str(sliced),{'layer_height':'0.16'})
    assert report['checks']['no_unrequested_saved_changes'] is False
    assert {c['scope'] for c in report['unexpected_changes']}=={'structure','special_file'}
    assert report['checks']['geometry_unchanged'] is True
    assert report['print_ready'] is False


@pytest.mark.parametrize('count,truncated',[(200,False),(201,True)])
def test_range_object_output_boundary_is_explicit(project,tmp_path,count,truncated):
    files,source=project
    target=changed_project(source,tmp_path/'boundary.3mf',{RANGES:'<objects>'+''.join(f'<object id="{i}"/>' for i in range(1,count+1))+'</objects>'})
    result=special(files,target,'height_range')
    assert result['object_count']==count
    assert len(result['objects'])==200
    assert result['truncated'] is truncated


def test_total_range_option_and_curve_point_budgets_keep_true_counts(project,tmp_path):
    files,source=project
    options=''.join(f'<option opt_key="unknown_{i}">raw</option>' for i in range(1001))
    ranges=''.join(f'<range min_z="{i}" max_z="{i+1}"/>' for i in range(201))
    curves='\n'.join(f'object_id={i}|'+';'.join(f'{p};.2' for p in range(201)) for i in range(1,12))
    target=changed_project(source,tmp_path/'budgets.3mf',{
        RANGES:'<objects><object id="1"><range min_z="-1" max_z="0">'+options+'</range>'+ranges+'</object></objects>',PROFILE:curves})
    result=files.structure(target)['special_scopes']
    height=result['height_range']
    assert height['range_count']==202 and height['option_count']==1001
    assert len(height['objects'][0]['ranges'])==200
    assert len(height['objects'][0]['ranges'][0]['options'])==1000
    assert height['truncated'] is True
    profile=result['variable_layer_height']
    assert profile['point_count']==2211
    assert sum(len(obj['points']) for obj in profile['objects'])==2000
    assert profile['truncated'] is True


@pytest.mark.parametrize('raw',['1_0','١٠','１０'])
@pytest.mark.parametrize('member',[RANGES,PROFILE])
def test_non_ascii_or_python_only_number_literals_are_rejected(project,tmp_path,raw,member):
    files,source=project
    content=('<objects><object id="1"><range min_z="'+raw+'" max_z="20"/></object></objects>' if member==RANGES
        else 'object_id=1|0;.2;'+raw+';.12;20;.2')
    target=changed_project(source,tmp_path/'numeric-grammar.3mf',{member:content})
    for read in [files.structure,files.effective]:
        with pytest.raises(ValueError,match='malformed number'):
            read(target)


@pytest.mark.parametrize('xml',[
    '<objects><obj id="1"><range min_z="0" max_z="10"/></obj></objects>',
    '<objects><object id="1"><ranges min_z="0" max_z="10"/></object></objects>',
    '<objects><object id="1"><range min_z="0" max_z="10"><opt opt_key="x">0.12</opt></range></object></objects>',
    '<objects><object id="1"><range min_z="0" max_z="10"><option opt_key="x">0.<x/>12</option></range></object></objects>',
    '<objects>lost<object id="1"/></objects>',
    '<objects><object id="1">lost</object></objects>',
    '<objects><object id="1"><range min_z="0" max_z="10">lost</range></object></objects>',
    '<objects><object id="1"/>lost</objects>',
    '<objects><object id="1"><range min_z="0" max_z="10"/>lost</object></objects>',
    '<objects><object id="1"><range min_z="0" max_z="10"><option opt_key="x">0.12</option>lost</range></object></objects>',
])
def test_unsupported_range_hierarchy_and_mixed_text_do_not_disappear(project,tmp_path,xml):
    files,source=project
    target=changed_project(source,tmp_path/'unsupported-xml.3mf',{RANGES:xml})
    for read in [files.structure,files.effective]:
        with pytest.raises(ValueError,match='height_range.*unsupported XML'):
            read(target)
