"""Fixed source emplace literals are choices, without claiming compiled visibility."""
import json
import zipfile

import pytest

from bambu_mcp.projects import ProjectFiles
from bambu_mcp.routes import SourceRoutes, build_routes


HEADER = '''
PRINT_CONFIG_CLASS_DEFINE(
 PrintObjectConfig,
 ((ConfigOptionEnum, brim_type))
)
PRINT_CONFIG_CLASS_DEFINE(
 PrintRegionConfig,
 ((ConfigOptionInt, wall_loops))
)
'''


def build(config):
    return build_routes("", config, HEADER)


def test_emplace_and_push_literals_keep_source_order_and_deduplicate():
    result = build('''
def = this->add("brim_type", coEnum);
def->enum_values.emplace_back("auto_brim");
def->enum_values.push_back("outer_only");
def->enum_values.emplace_back("no_brim");
def->enum_values.push_back("auto_brim");
''')
    assert result["parameters"]["brim_type"]["enum_values"] == ["auto_brim", "outer_only", "no_brim"]


def test_emplace_literals_in_comments_and_disabled_blocks_are_excluded():
    result = build('''
def = this->add("brim_type", coEnum);
// def->enum_values.emplace_back("commented");
/* def->enum_values.emplace_back("also_commented"); */
#if 0
def->enum_values.emplace_back("disabled");
#else
def->enum_values.emplace_back("outer_only");
#endif
''')
    assert result["parameters"]["brim_type"]["enum_values"] == ["outer_only"]


def test_unknown_build_conditions_remain_alternatives_not_native_claims():
    result = build('''
def = this->add("brim_type", coEnum);
#ifdef PUBLIC_BUILD
def->enum_values.emplace_back("public_choice");
#else
def->enum_values.emplace_back("alternate_choice");
#endif
''')
    assert result["parameters"]["brim_type"]["enum_values"] == ["public_choice", "alternate_choice"]
    assert "unknown preprocessor conditions retained as alternatives; not a compiled UI" in result["limitations"]


def test_only_enum_value_literals_are_added_not_labels_or_dynamic_arguments():
    result = build('''
def = this->add("brim_type", coEnum);
def->enum_labels.emplace_back("Display only");
def->enum_values.emplace_back(dynamic_choice);
def->enum_values.emplace_back("outer_only");
def = this->add("other", coEnum);
def->enum_values.emplace_back("other_choice");
''')
    assert result["parameters"]["brim_type"]["enum_values"] == ["outer_only"]
    assert result["parameters"]["other"]["enum_values"] == ["other_choice"]


def test_initializer_enums_still_survive_emplace_support():
    result = build('''
def = this->add("brim_type", coEnum);
def->enum_values = {"auto_brim", "outer_only"};
def->enum_values.emplace_back("no_brim");
''')
    assert set(result["parameters"]["brim_type"]["enum_values"]) == {"auto_brim", "outer_only", "no_brim"}


def test_bundled_fixed_brim_choices_include_source_emplace_literals():
    parameter = SourceRoutes().parameter("brim_type")
    assert parameter["enum_values"] == ["auto_brim", "brim_ears", "outer_only", "inner_only", "outer_and_inner", "no_brim"]
    assert parameter["evidence"] == "fixed_source_schema_and_routes_not_live_UI_acceptance"


@pytest.mark.parametrize("scope,object_id", [("global", None), ("object", "14")])
@pytest.mark.parametrize("value,valid", [("outer_only", True), ("made_up_choice", False)])
def test_real_project_validation_accepts_fixed_choices_and_rejects_unknowns(tmp_path, scope, object_id, value, valid):
    path = tmp_path / "source.3mf"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("Metadata/project_settings.config", json.dumps({"brim_type": "auto_brim"}))
        archive.writestr("Metadata/model_settings.config", '<config><object id="14"/></config>')
    before = path.read_bytes()
    project = ProjectFiles(tmp_path / "variants", {"brim_type": {"definitions": [{"config_type": "coEnum"}]}})
    result = project.validate_updates(path, {"brim_type": value}, scope=scope, object_id=object_id)
    assert result["valid"] is valid
    assert result["hardware_compatibility_verified"] is False
    if not valid:
        assert "enum value not in fixed source choices" in result["errors"][0]
    assert path.read_bytes() == before
    assert not project.output_root.exists()
