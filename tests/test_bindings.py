from bambu_mcp.bindings import locate_controls


def control(id, kind, name, rect, parent=10, visible=True, value=None):
    return {"id": id, "type": kind, "name": name, "rect": rect, "parent_hwnd": parent,
            "visible": visible, "enabled": True, "value": value}


def test_row_binding_distinguishes_section_title_from_parameter_label():
    controls = [control("header", "Text", "层高", [10, 10, 70, 30], parent=1),
                control("label", "Text", "层高", [20, 40, 80, 60]),
                control("value", "Edit", "0.2", [150, 40, 250, 60], value="0.2")]
    result = locate_controls(controls, ["层高", "Layer height"])
    assert result["status"] == "unique"
    assert result["candidates"][0]["element_id"] == "value"
    assert result["candidates"][0]["read_value"] == "0.2"


def test_duplicate_rows_do_not_silently_choose_global_or_object_scope():
    controls = [control("a", "Text", "层高", [0, 0, 50, 20], parent=1),
                control("av", "Edit", "0.2", [60, 0, 120, 20], parent=1),
                control("b", "Text", "层高", [0, 40, 50, 60], parent=2),
                control("bv", "Edit", "0.1", [60, 40, 120, 60], parent=2)]
    result = locate_controls(controls, ["层高"])
    assert result["status"] == "ambiguous"
    assert {c["element_id"] for c in result["candidates"]} == {"av", "bv"}


def test_hidden_controls_and_unrelated_rows_are_not_bound():
    controls = [control("a", "Text", "层高", [0, 0, 50, 20]),
                control("hidden", "Edit", "0.2", [60, 0, 120, 20], visible=False),
                control("other", "Edit", "0.3", [60, 80, 120, 100])]
    assert locate_controls(controls, ["层高"])["status"] == "not_found"


def test_native_checkbox_can_bind_its_own_exact_caption():
    controls = [control("support", "CheckBox", "启用支撑", [0, 0, 100, 20], value=True)]
    result = locate_controls(controls, ["启用支撑"])
    assert result["status"] == "unique"
    assert result["candidates"][0]["read_value"] is True
