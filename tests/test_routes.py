"""Routes describe source construction, never pretend to be live control IDs."""
import pytest


TAB = '''
void TabPrint::build() {
 auto page = add_options_page(L("Quality"), "empty");
 auto optgroup = page->new_optgroup(L("Layer height"), L"group");
 optgroup->append_single_option_line("layer_height");
 // optgroup->append_single_option_line("commented_key");
 #if 0
 optgroup->append_single_option_line("disabled_key");
 #endif
 page = add_options_page(L("Strength"), "empty");
 optgroup = page->new_optgroup(L("Walls"), L"group");
 optgroup->append_single_option_line("wall_loops");
}
void TabFilament::build() {
 auto page = add_options_page(L("Cooling"), "empty");
 auto optgroup = page->new_optgroup(L("Fan"), L"fan");
 optgroup->append_single_option_line("fan_speed");
}
'''
CONFIG = '''
def = this->add("seam_position", coEnum);
def->enum_values.push_back("aligned");
def->enum_values.push_back("random");
def->mode = comSimple;
def = this->add("wall_loops", coInt);
def->min = 0; def->max = 1000;
'''
HEADER = '''
PRINT_CONFIG_CLASS_DEFINE(
 PrintObjectConfig,
 ((ConfigOptionFloat, layer_height))
 ((ConfigOptionBool, enable_support))
)
PRINT_CONFIG_CLASS_DEFINE(
 PrintRegionConfig,
 ((ConfigOptionInt, wall_loops))
)
'''


def build():
    from bambu_mcp.routes import build_routes
    return build_routes(TAB, CONFIG, HEADER)


def test_routes_keep_page_group_and_source_line_without_dead_code():
    data = build()
    route = data["parameters"]["layer_height"]["routes"][0]
    assert route["page"] == "Quality"
    assert route["group"] == "Layer height"
    assert route["section"] == "process"
    assert route["line"] == 5
    assert "disabled_key" not in data["parameters"]
    assert "commented_key" not in data["parameters"]


def test_scopes_follow_object_region_classes_not_all_global_keys():
    data = build()
    scopes = data["scopes"]
    assert "layer_height" in scopes["object"]
    assert "layer_height" not in scopes["part"]
    assert "wall_loops" in scopes["part"]
    assert "layer_height" in scopes["height_range"]


def test_literal_enum_values_and_bounds_are_retained():
    data = build()
    assert data["parameters"]["seam_position"]["enum_values"] == ["aligned", "random"]
    assert data["parameters"]["wall_loops"]["bounds"] == {"min":0.0,"max":1000.0}


def test_string_with_url_is_not_removed_as_a_comment():
    from bambu_mcp.routes import strip_comments
    assert '"https://example.invalid/a"' in strip_comments('x="https://example.invalid/a"; // comment')


def test_if_zero_else_keeps_only_the_active_branch():
    from bambu_mcp.routes import strip_comments, strip_disabled
    result = strip_disabled(strip_comments('#if 0\ndead();\n#else\nlive();\n#endif\n'))
    assert "dead()" not in result and "live()" in result


def test_printer_name_prefix_and_nonvoid_helpers_route_to_printer():
    from bambu_mcp.routes import build_routes
    source = '''
PageShp TabPrinter::build_kinematics_page() {
 auto page = add_options_page(L("Motion ability"), "cog");
 auto optgroup = page->new_optgroup(L("Limits"), L"limits");
 optgroup->append_single_option_line("machine_max_speed_x");
}
'''
    result = build_routes(source, CONFIG, HEADER)
    route = result["parameters"]["machine_max_speed_x"]["routes"][0]
    assert route["section"] == "printer"
    assert route["page"] == "Motion ability"
