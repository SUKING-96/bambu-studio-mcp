import json
import pytest
from bambu_mcp.profiles import BundledProfiles


@pytest.fixture
def profiles(tmp_path):
    folder = tmp_path / "machine"
    folder.mkdir()
    (folder / "base.json").write_text(json.dumps({"name": "base", "instantiation": "false", "machine_max_speed_x": ["500"], "nozzle_diameter": ["0.4"]}), encoding="utf-8")
    (folder / "A1.json").write_text(json.dumps({"name": "Bambu Lab A1", "inherits": "base", "instantiation": "true", "machine_max_speed_x": ["300"]}), encoding="utf-8")
    return BundledProfiles(tmp_path)


def test_listing_hides_base_templates_but_preserves_exact_profile_ids(profiles):
    result = profiles.list("machine", "A1")
    assert result["profiles"][0]["id"] == "machine/A1.json"
    assert result["total"] == 1


def test_inheritance_is_resolved_without_claiming_live_effective_values(profiles):
    result = profiles.details("machine/A1.json")
    assert result["resolved_settings"]["machine_max_speed_x"] == ["300"]
    assert result["resolved_settings"]["nozzle_diameter"] == ["0.4"]
    assert result["origins"]["nozzle_diameter"] == "machine/base.json"
    assert result["complete"] is True
    assert result["evidence"] == "bundled_inheritance_not_live_project_or_hardware_acceptance"


@pytest.mark.parametrize("profile_id", ["../secret.json", "C:/secret.json", "machine/../../secret.json"])
def test_profile_reader_never_leaves_the_shipped_profile_index(profiles, profile_id):
    with pytest.raises(ValueError): profiles.details(profile_id)


def test_missing_parent_is_reported_instead_of_inventing_default_values(profiles):
    folder = profiles.root / "machine"
    (folder / "broken.json").write_text(json.dumps({"name": "broken", "inherits": "absent"}), encoding="utf-8")
    result = BundledProfiles(profiles.root).details("machine/broken.json")
    assert result["complete"] is False
    assert result["unresolved_parents"] == ["absent"]


def test_cyclic_inheritance_stops_with_a_clear_error(profiles):
    folder = profiles.root / "machine"
    (folder / "base.json").write_text(json.dumps({"name": "base", "inherits": "Bambu Lab A1"}), encoding="utf-8")
    with pytest.raises(ValueError, match="cycle"):
        BundledProfiles(profiles.root).details("machine/A1.json")
