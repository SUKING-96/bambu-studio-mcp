import pytest
from test_core import FakeDesktop
from bambu_mcp.core import Session, GuardError


def test_named_save_as_uses_one_action_and_preserves_followup_observation():
    session = Session(FakeDesktop(), mode="interactive")
    obs = session.observe(42, screenshot=True)
    result = session.act(obs["observation_id"], "command", command="save_project_as_dialog")
    assert result["outcome"] == "observed_after_action"
    assert result["observation"]["observation_id"] != obs["observation_id"]


@pytest.mark.parametrize("command", ["Win+R", "powershell", "save_project;cmd.exe"])
def test_named_commands_do_not_accept_arbitrary_shortcuts_or_shell(command):
    desktop = FakeDesktop()
    session = Session(desktop, mode="interactive")
    obs = session.observe(42, screenshot=True)
    with pytest.raises(GuardError, match="unknown"):
        session.act(obs["observation_id"], "command", command=command)
    assert not desktop.events


def test_model_commands_do_not_run_inside_text_fields():
    desktop = FakeDesktop()
    desktop.state["elements"][0]["focused"] = True
    session = Session(desktop, mode="interactive")
    obs = session.observe(42, screenshot=True)
    with pytest.raises(GuardError, match="text field"):
        session.act(obs["observation_id"], "command", command="select_all")
    assert not desktop.events


def test_official_update_requires_rechecking_named_shortcut_map():
    desktop = FakeDesktop()
    desktop.state["window"]["app_version"] = "03.00.00.00"
    session = Session(desktop, mode="interactive")
    obs = session.observe(42, screenshot=True)
    with pytest.raises(GuardError, match="version"):
        session.act(obs["observation_id"], "command", command="open_project_dialog")
    assert not desktop.events


def test_model_tools_have_fixed_source_shortcuts_and_require_observed_canvas_focus():
    from bambu_mcp.commands import COMMANDS
    for name,key in [('move','m'),('rotate','r'),('scale','s'),('cut','c'),('lay_on_face','f'),('support_paint','l'),('seam_paint','p'),('color_paint','n'),('text','t')]:
        command=COMMANDS['tool_'+name]
        assert command['keys']==key
        assert command['requires_canvas_focus'] is True
        assert command['source'].startswith('https://github.com/bambulab/BambuStudio/blob/')
    d=FakeDesktop(); s=Session(d,mode='interactive'); o=s.observe(42,screenshot=True)
    with pytest.raises(GuardError,match='canvas'):
        s.act(o['observation_id'],'command',command='tool_move')
    assert not d.events
