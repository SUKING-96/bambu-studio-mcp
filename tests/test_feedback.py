"""Reported trials are local, immutable records, not automatic preset approvals."""
import math
import pytest
from test_review import workflow


def store(tmp_path):
    from bambu_mcp.feedback import TrialStore
    return TrialStore(tmp_path/'trial-records')


def trial(workflow, **kwargs):
    _,_,project,sliced=workflow
    return dict(project=project,sliced=str(sliced),outcome='partial',
        context={'printer_model':'Bambu Lab A1','nozzle_diameter':0.4,'plate':'Textured PEI','materials':['Bambu PLA Basic']},
        observations='首层正常，接缝有小凸点。',measurements={'x_mm':20.15},**kwargs)


def test_feedback_binds_saved_files_and_preserves_reported_evidence(workflow,tmp_path):
    records=store(tmp_path)
    result=records.record(**trial(workflow))
    item=records.read(result['id'])
    assert len(item['project_sha256'])==64 and len(item['slice_sha256'])==64
    assert item['evidence']=='user_reported_physical_trial'
    assert item['general_preset_validated'] is False
    assert records.list('接缝')['records'][0]['id']==result['id']


def test_reading_empty_store_does_not_create_it(tmp_path):
    records=store(tmp_path)
    assert records.list()['records']==[]
    assert not records.root.exists()


@pytest.mark.parametrize('change',[
    {'outcome':'perfect'}, {'context':{'printer_model':'A1'}},
    {'measurements':{'x_mm':float('nan')}}, {'observations':''},
])
def test_invalid_trials_are_not_written(workflow,tmp_path,change):
    records=store(tmp_path)
    args=trial(workflow); args.update(change)
    with pytest.raises(ValueError): records.record(**args)
    assert not records.root.exists()


def test_feedback_read_rejects_path_escape(tmp_path):
    with pytest.raises(ValueError): store(tmp_path).read('../../secret')
