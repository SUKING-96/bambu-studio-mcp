"""Source toggle predictions are not observed UI state or print approval."""
import pytest

from bambu_mcp.conditions import explain_conditions


VERSION = "02.08.04.57"


def field(key, settings=None, version=VERSION):
    result = explain_conditions([key], settings or {}, version)
    assert result["ui_verified"] is False
    assert result["context_source"] == "caller_supplied_not_live_UI"
    return result["parameters"][0]


@pytest.mark.parametrize("settings,expected", [
    ({"enable_support": False, "raft_layers": 0}, False),
    ({"enable_support": "0", "raft_layers": "2"}, True),
    ({"enable_support": ["1"]}, True),
    ({"raft_layers": 1}, True),
    ({"enable_support": False}, None),
    ({"enable_support": "not a bool", "raft_layers": 0}, None),
])
def test_support_accounts_for_raft_and_three_valued_or(settings, expected):
    assert field("support_type", settings)["predicted_enabled"] is expected


@pytest.mark.parametrize("kind,expected", [
    ("normal(auto)", True), ("tree(auto)", True),
    ("normal(manual)", False), ("tree(manual)", False),
    ("hybrid(auto)", None), ("tree", None),
])
def test_support_angle_uses_exact_versioned_auto_enum(kind, expected):
    item = field("support_threshold_angle", {"enable_support": True, "support_type": kind})
    assert item["predicted_enabled"] is expected
    assert item["predicted_visible"] is None


def test_false_support_short_circuits_unknown_type_without_guessing_it():
    item = field("support_threshold_angle", {"enable_support": False, "raft_layers": 0})
    assert item["predicted_enabled"] is False
    assert item["dependencies"]["support_type"]["status"] == "missing"


def test_raft_does_not_enable_tree_branch_controls():
    item = field("tree_support_branch_angle", {
        "enable_support": False, "raft_layers": 3, "support_type": "tree(auto)"})
    assert item["predicted_enabled"] is False
    assert item["predicted_visible"] is False


@pytest.mark.parametrize("kind,expected", [("tree(auto)", True), ("tree(manual)", False), ("normal(auto)", False)])
def test_critical_regions_requires_automatic_tree_support(kind, expected):
    item = field("support_critical_regions_only", {"enable_support": True, "support_type": kind})
    assert item["predicted_visible"] is expected
    assert item["predicted_enabled"] is None


@pytest.mark.parametrize("kind,expected", [("no ironing", False), ("top", True), ("topmost", True), ("solid", True), ("none", None)])
def test_ironing_controls_visibility_without_inventing_enabled_state(kind, expected):
    item = field("ironing_speed", {"ironing_type": kind})
    assert item["predicted_visible"] is expected
    assert item["predicted_enabled"] is None


def test_arachne_visibility_and_last_enabled_assignment_are_distinct():
    settings = {"wall_generator": "arachne", "wall_loops": 0}
    assert field("wall_transition_length", settings)["predicted_visible"] is True
    assert field("detect_thin_wall", settings)["predicted_enabled"] is False
    assert field("detect_thin_wall", {"wall_generator": "classic", "wall_loops": 0})["predicted_enabled"] is True


@pytest.mark.parametrize("value", [True, -1, "-1", 0.5, [], ["0", "1"], {"value": 1}])
def test_raft_invalid_shape_does_not_coerce_to_enabled(value):
    assert field("support_type", {"enable_support": False, "raft_layers": value})["predicted_enabled"] is None


@pytest.mark.parametrize("version", ["", "2.8.4", "02.09.00.00"])
def test_missing_or_different_version_keeps_all_dimensions_unknown(version):
    item = field("ironing_speed", {"ironing_type": "top"}, version)
    assert item["predicted_visible"] is None
    assert item["reason"] == "version_not_matched"


def test_uncovered_parameter_stays_unknown_and_inputs_are_not_mutated():
    settings = {"enable_support": ["1"], "private_unused": "do not echo"}
    result = explain_conditions(["layer_height"], settings, VERSION)
    item = result["parameters"][0]
    assert item["reason"] == "rule_not_covered"
    assert item["predicted_enabled"] is None and item["predicted_visible"] is None
    assert item["field_presence_verified"] is False
    assert "private_unused" not in str(result)
    assert settings == {"enable_support": ["1"], "private_unused": "do not echo"}


def test_source_references_bind_exact_commit_hash_and_separate_toggle_dimensions():
    item = field("tree_support_branch_distance", {"enable_support": True, "support_type": "tree(manual)"})
    assert item["predicted_enabled"] is True and item["predicted_visible"] is True
    assert item["source"]["commit"] == "f977235e6d736c4c0b650520ac5a5b72cbfe9244"
    assert item["source"]["sha256"] == "3d8f26fcb863a4c54cfd5bc587bf390d7b95c88fd7017b1c187c18b2329a57bd"
    assert "ConfigManipulation.cpp#L1056-L1062" in item["source"]["url"]


@pytest.mark.parametrize("keys", [[], ["x"] * 51, "ironing_speed", [True], ["x\n"]])
def test_bounded_explicit_parameter_requests(keys):
    with pytest.raises(ValueError, match="keys"):
        explain_conditions(keys, {}, VERSION)


def test_bad_context_type_is_rejected():
    with pytest.raises(ValueError, match="settings"):
        explain_conditions(["support_type"], [], VERSION)


def test_new_version_uses_its_own_reviewed_source_hash_and_line_numbers():
    result = explain_conditions(["support_threshold_angle", "ironing_speed", "detect_thin_wall"], {
        "enable_support": True, "support_type": "tree(auto)",
        "ironing_type": "top", "wall_generator": "arachne"}, "02.09.02.65")
    assert result["target_version"] == "02.09.02.65"
    rows = result["parameters"]
    assert rows[0]["predicted_enabled"] is True
    assert rows[1]["predicted_visible"] is True
    assert rows[2]["predicted_enabled"] is False
    assert rows[0]["source"]["commit"] == "7aff212e8ab491fb29065973e65de5e5fe0918b8"
    assert rows[0]["source"]["sha256"] == "1b539b734fe27926298db071b79d05d891d75612f273a787ab1cd3b431ecb75c"
    assert rows[0]["source"]["lines"] == [955, 978]
    assert rows[1]["source"]["lines"] == [1016, 1019]
    assert rows[2]["source"]["lines"] == [1100, 1104]
    assert result["ui_verified"] is False


def test_unreviewed_newer_patch_is_not_inferred_from_supported_new_version():
    item = field("ironing_speed", {"ironing_type": "top"}, "02.09.02.66")
    assert item["reason"] == "version_not_matched"
    assert item["predicted_visible"] is None
