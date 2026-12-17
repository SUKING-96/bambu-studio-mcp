"""Exercise the version gate and the recorded popup. All dispatch here is simulated."""
from pathlib import Path
from copy import deepcopy
import json
import pytest
from bambu_mcp.core import GuardError
from bambu_mcp.menus import menu_selection_target
from bambu_mcp.native import _failure_record
from test_menu_selection import MenuDesktop, ready


def setup_desktop():
    d=MenuDesktop()
    d.state["window"].update(app_version="02.09.02.65",
        app_version_source="on_disk_PE_metadata_not_loaded_binary_verification",
        app_version_error=None,executable_file_identity=[100,200,300,400,500])
    return d


@pytest.mark.parametrize("change",[
    {"app_version":"02.09.02.66"}, {"app_version_source":"stale"}, {"app_version_error":"unavailable"},
    {"executable_file_identity":[1,2,3,4,False]}, {"executable_file_identity":[]}, {"executable_file_identity":None}
])
def test_unverified_version_cannot_select(change):
    d=setup_desktop()
    d.state["window"].update(change)
    _,session,token=ready(d)
    with pytest.raises(GuardError,match="version"):
        session.select_menu_item(token,d.state["menus"][0]["path"])
    assert not d.events


def test_replay_exact_recorded_popup_metadata_without_input():
    path=Path(__file__).resolve().parents[1]/"artifacts/native-20261213-r2/gui-a/042-active-menu.json"
    if not path.exists():
        pytest.skip("development-only native menu capture")
    rows=json.loads(path.read_bytes())["items"]
    first=next(t for t in rows if t["path"]==["克隆\tCtrl+K"])
    desktop=setup_desktop()
    # Use the recorded HMENU data with a fake window, image and test-only driver.
    state=desktop.observe(42,screenshot=True)
    state["menus"]=rows
    state["elements"][0].update(identity=["menu",first["menu_handle"],first["path_indices"][0]],
                                name=first["text"],rect=first["rect"])
    assert menu_selection_target(state,first["path"])["name"]=="克隆\tCtrl+K"
    with pytest.raises(ValueError, match="missing"):
        menu_selection_target(state,["克隆"])
    original=deepcopy(first)
    first["enabled"]=False
    with pytest.raises(ValueError, match="disabled"):
        menu_selection_target(state,original["path"])
    assert not desktop.events


def test_29_uses_same_single_action_flow():
    d=setup_desktop()
    _,session,token=ready(d)
    path=d.state["menus"][0]["path"]
    result=session.select_menu_item(token,path)
    assert result["outcome"]=="observed_after_action"
    with pytest.raises(GuardError):
        session.select_menu_item(token,path)
    assert len(d.events)==1


def test_generic_conflict_is_not_a_sequential_collision(tmp_path):
    file=tmp_path/"result.json"
    sample={"plate_index":1,"return_code":-64,"error_string":"Object conflicts were detected. Check the preview."}
    file.write_text(json.dumps(sample))
    result=_failure_record(tmp_path,1,4294967232)
    assert result["failure"]=="object_conflicts_detected"
    assert result["native_return_code"]==-64 and result["status"]=="failed"
    assert not _failure_record(tmp_path,1,-63)
    assert not _failure_record(tmp_path,2,-64)
    file.write_text(json.dumps({**sample,"error_string":"unconfirmed"}))
    assert "failure" not in _failure_record(tmp_path,1,-64)
