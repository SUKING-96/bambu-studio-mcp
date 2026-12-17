"""External UI regressions: clipping, multiline and asynchronous modal creation."""
from copy import deepcopy
import pytest
from bambu_mcp.core import Session, GuardError
from test_core import FakeDesktop


def test_native_rect_intersection_excludes_scrolled_off_controls():
    from bambu_mcp.windows import clip_rect
    assert clip_rect([0,100,100,120],[[0,0,90,80]]) is None
    assert clip_rect([0,70,100,90],[[0,0,90,80]])==[0,70,90,80]


def test_edit_outside_ancestor_viewport_is_rejected_before_input():
    d=FakeDesktop(); d.state['elements'][0]['center_in_viewport']=False
    s=Session(d,mode='interactive'); o=s.observe(42)
    with pytest.raises(GuardError,match='viewport'):
        s.act(o['observation_id'],'set_text',element_id='0',value='0.16')
    assert d.events==[]


def test_multiline_requires_explicit_multiline_edit_and_preserves_literal_text():
    d=FakeDesktop(); d.state['elements'][0]['multiline']=True
    original=d.perform
    def perform(state,action,element,args):
        if action=='set_multiline':
            d.events.append((action,element,args))
            d.state['elements'][0]['value']=args['value'].replace('\n','\r\n')
        else: original(state,action,element,args)
    d.perform=perform
    s=Session(d,mode='interactive'); o=s.observe(42)
    result=s.act(o['observation_id'],'set_multiline',element_id='0',value='; test {literal}\nG1 X0\n')
    assert result['outcome']=='value_verified'


def test_multiline_cannot_be_sent_to_a_single_line_numeric_edit():
    d=FakeDesktop(); s=Session(d,mode='interactive'); o=s.observe(42)
    with pytest.raises(GuardError,match='multiline'):
        s.act(o['observation_id'],'set_multiline',element_id='0',value='a\nb')
    assert d.events==[]


def test_delayed_modal_is_observed_without_repeating_input():
    d=FakeDesktop(); original=d.perform; calls=[0]
    def perform(*args,**kwargs):
        original(*args,**kwargs)
        d.state['window'].update(hwnd=99,owner_hwnd=42,title='打开')
    d.perform=perform
    def windows():
        calls[0]+=1
        return [] if calls[0]<3 else [deepcopy(d.state['window'])]
    d.windows=windows
    def observe(hwnd,screenshot=False):
        if hwnd!=d.state['window']['hwnd']: raise RuntimeError('dialog transition')
        return deepcopy(d.state)
    d.observe=observe
    s=Session(d,mode='interactive'); o=s.observe(42)
    result=s.act(o['observation_id'],'key',key='Enter')
    assert result['outcome']=='observed_after_action'
    assert result['observation']['window']['hwnd']==99
    assert len(d.events)==1


def test_stroke_rejects_any_out_of_image_point_before_input():
    d=FakeDesktop(); s=Session(d,mode='interactive'); o=s.observe(42,screenshot=True)
    with pytest.raises(GuardError,match='stroke'):
        s.act(o['observation_id'],'stroke',points=[[10,20],[2000,30]])
    assert not d.events
