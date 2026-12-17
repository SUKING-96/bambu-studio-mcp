"""Bounded, reviewed source toggle predictions; never a live UI assertion."""
import re
from . import conditions_29


TARGET_VERSION = "02.08.04.57"
COMMIT = "f977235e6d736c4c0b650520ac5a5b72cbfe9244"
SOURCE_SHA256 = "3d8f26fcb863a4c54cfd5bc587bf390d7b95c88fd7017b1c187c18b2329a57bd"
NEW_VERSION = "02.09.02.65"
NEW_COMMIT = "7aff212e8ab491fb29065973e65de5e5fe0918b8"
NEW_SOURCE_SHA256 = "1b539b734fe27926298db071b79d05d891d75612f273a787ab1cd3b431ecb75c"
NEW_LINES = {"support": (955, 977), "support_auto": (955, 978),
             "tree": (981, 987), "critical": (981, 988),
             "ironing": (1016, 1019), "arachne": (1100, 1103), "thin": (1100, 1104)}
SUPPORT_TYPES = {"normal(auto)", "tree(auto)", "normal(manual)", "tree(manual)"}
AUTO_TYPES = {"normal(auto)", "tree(auto)"}
TREE_TYPES = {"tree(auto)", "tree(manual)"}

# Explicit reviewed rules, not an interpreter for C++ or caller expressions.
# toggle_field changes enabled; toggle_line changes visible. Uncovered
# dimensions stay unknown even when the other source toggle is determined.
RULES = {
    "support_type": ("support", (1037, 1052), "enable_support || raft_layers > 0"),
    "support_threshold_angle": ("support_auto", (1037, 1053), "(enable_support || raft_layers > 0) && is_auto(support_type)"),
    "tree_support_branch_angle": ("tree", (1056, 1062), "enable_support && is_tree(support_type)"),
    "tree_support_branch_distance": ("tree", (1056, 1062), "enable_support && is_tree(support_type)"),
    "support_critical_regions_only": ("critical", (1056, 1063), "enable_support && is_tree(support_type) && is_auto(support_type)"),
    **{key: ("ironing", (1091, 1094), "ironing_type != NoIroning")
       for key in ("ironing_speed", "ironing_flow", "ironing_spacing")},
    **{key: ("arachne", (1158, 1161), "wall_generator == Arachne")
       for key in ("wall_transition_length", "wall_transition_filter_deviation", "wall_transition_angle")},
    # The later assignment at 1162 overrides the earlier wall-count toggle.
    "detect_thin_wall": ("thin", (1158, 1162), "wall_generator != Arachne"),
}
DEPENDENCIES = {
    "support": ("enable_support", "raft_layers"),
    "support_auto": ("enable_support", "raft_layers", "support_type"),
    "tree": ("enable_support", "support_type"),
    "critical": ("enable_support", "support_type"),
    "ironing": ("ironing_type",),
    "arachne": ("wall_generator",),
    "thin": ("wall_generator",),
}


def _dependency(key, settings):
    if key not in settings:
        return {"status": "missing", "value": None}
    value = settings[key]
    if isinstance(value, list):
        value = value[0] if len(value) == 1 else None
    valid = False
    if key == "enable_support":
        if isinstance(value, bool):
            valid = True
        elif type(value) is int and value in (0, 1):
            value, valid = bool(value), True
        elif isinstance(value, str) and value in {"0", "1", "false", "true"}:
            value, valid = value in {"1", "true"}, True
    elif key == "raft_layers":
        if isinstance(value, str) and re.fullmatch(r"[0-9]{1,9}", value):
            value = int(value)
        valid = type(value) is int and 0 <= value <= 1_000_000
    else:
        choices = {"support_type": SUPPORT_TYPES,
                   "ironing_type": {"no ironing", "top", "topmost", "solid"},
                   "wall_generator": {"classic", "arachne"}}[key]
        valid = isinstance(value, str) and value in choices
    return {"status": "known" if valid else "invalid", "value": value if valid else None}


def _and(*values):
    return False if False in values else None if None in values else True


def _or(*values):
    return True if True in values else None if None in values else False


def _member(value, choices):
    return None if value is None else value in choices


def explain_conditions(keys, settings, app_version=""):
    """Predict only reviewed toggles from explicitly supplied effective values.

    Scalar and one-element saved-config arrays are accepted; ambiguous arrays,
    malformed values, missing prerequisites and version drift remain unknown.
    No files, UI, processes, expressions or device commands are accessed.
    """
    if (not isinstance(keys, list) or not 1 <= len(keys) <= 50 or
            any(not isinstance(key, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,127}", key) for key in keys)):
        raise ValueError("keys must contain 1..50 explicit parameter names")
    if not isinstance(settings, dict) or len(settings) > 1000:
        raise ValueError("settings must be a dictionary with at most 1000 keys")
    if not isinstance(app_version, str) or len(app_version) > 64:
        raise ValueError("app_version must be a bounded version string")
    parameters = []
    for key in keys:
        item = {"key": key, "predicted_enabled": None, "predicted_visible": None,
                "field_presence_verified": False, "dependencies": {}, "source": None,
                "reason": "rule_not_covered"}
        if key in RULES:
            group, lines, expression = RULES[key]
            commit, source_hash = COMMIT, SOURCE_SHA256
            if app_version == NEW_VERSION:
                commit, source_hash, lines = NEW_COMMIT, NEW_SOURCE_SHA256, NEW_LINES[group]
            source_url = f"https://github.com/bambulab/BambuStudio/blob/{commit}/src/slic3r/GUI/ConfigManipulation.cpp"
            item["source"] = {"file": "src/slic3r/GUI/ConfigManipulation.cpp",
                              "commit": commit, "sha256": source_hash,
                              "lines": list(lines), "url": f"{source_url}#L{lines[0]}-L{lines[1]}"}
            item["expression"] = expression
            dependencies = {name: _dependency(name, settings) for name in DEPENDENCIES[group]}
            item["dependencies"] = dependencies
            if app_version not in {TARGET_VERSION, NEW_VERSION}:
                item["reason"] = "version_not_matched"
            else:
                values = {name: info["value"] for name, info in dependencies.items()}
                support = values.get("enable_support")
                raft = values.get("raft_layers")
                have_support = _or(support, None if raft is None else raft > 0)
                auto = _member(values.get("support_type"), AUTO_TYPES)
                tree = _and(support, _member(values.get("support_type"), TREE_TYPES))
                if group in {"support", "support_auto"}:
                    item["predicted_enabled"] = have_support if group == "support" else _and(have_support, auto)
                elif group in {"tree", "critical"}:
                    item["predicted_visible"] = tree if group == "tree" else _and(tree, auto)
                    if group == "tree":
                        item["predicted_enabled"] = tree
                elif group == "ironing":
                    ironing = values["ironing_type"]
                    item["predicted_visible"] = None if ironing is None else ironing != "no ironing"
                else:
                    generator = values["wall_generator"]
                    if group == "arachne":
                        item["predicted_visible"] = None if generator is None else generator == "arachne"
                    else:
                        item["predicted_enabled"] = None if generator is None else generator != "arachne"
                resolved = item["predicted_enabled"] is not None or item["predicted_visible"] is not None
                item["reason"] = "source_toggle_predicted" if resolved else "prerequisites_unknown"
        elif app_version == NEW_VERSION and key in conditions_29.RULES:
            item.update(conditions_29.predict(key, settings))
        if app_version == NEW_VERSION and item["source"] is not None:
            conditions_29.qualify_mode(item, settings)
        parameters.append(item)
    return {"schema_version": 1, "target_version": app_version if app_version in {TARGET_VERSION, NEW_VERSION} else TARGET_VERSION,
            "supported_versions": [TARGET_VERSION, NEW_VERSION],
            "reported_app_version": app_version, "context_source": "caller_supplied_not_live_UI",
            "ui_verified": False, "covered_parameter_count": len(RULES) + (
                len(conditions_29.RULES) if app_version == NEW_VERSION else 0), "parameters": parameters,
            "limitations": ["Predictions describe source toggles, not actual field existence, current scope or UI mode.",
                            "Use effective values from the intended scope; saved values may differ from unsaved UI values.",
                            "Unknown dimensions and unsupported versions are never treated as enabled or visible.",
                            "No material recommendation, slice validation or physical print approval is provided."]}
