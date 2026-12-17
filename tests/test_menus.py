"""Read menu data without opening it or dispatching WM_COMMAND."""
from types import SimpleNamespace
import pytest


def test_menu_snapshot_keeps_paths_states_and_visible_rectangles():
    from bambu_mcp.menus import menu_snapshot
    gui=SimpleNamespace(GetMenuItemCount=lambda h:2 if h==10 else 1,
        GetMenuItemRect=lambda w,h,i:(0,i*20,100,(i+1)*20))
    rows={(10,0):dict(text='文件',state=0,submenu=20,item_id=1),
          (10,1):dict(text='禁用',state=3,submenu=0,item_id=2),
          (20,0):dict(text='打开',state=8,submenu=0,item_id=3)}
    result=menu_snapshot(gui,10,42,reader=lambda h,i:rows[h,i])
    assert result['items'][1]['path_indices']==[0,0]
    assert result['items'][1]['checked'] is True
    assert result['items'][2]['enabled'] is False
    assert result['actions_dispatched']==0


def test_menu_cycles_are_rejected_instead_of_recursing_forever():
    from bambu_mcp.menus import menu_snapshot
    gui=SimpleNamespace(GetMenuItemCount=lambda h:1,GetMenuItemRect=lambda *a:(0,0,0,0))
    with pytest.raises(ValueError,match='cycle'):
        menu_snapshot(gui,10,42,reader=lambda h,i:dict(text='loop',state=0,submenu=10,item_id=0))
