"""Preview the linked sparse/skin/skeleton infill values in saved 2.9 projects."""
from __future__ import annotations

from decimal import Decimal
import hashlib
import json
import re
import zipfile
import xml.etree.ElementTree as ET

from .native import check_project, verify_digest
from .projects import ProjectFiles
from .routes import SourceRoutes

VERSION = "02.09.02.65"
LINKS = {
    "sparse_infill_density": ("skeleton_infill_density", "skin_infill_density"),
    "sparse_infill_line_width": ("skeleton_infill_line_width", "skin_infill_line_width"),
}
PARAMETERS = ("sparse_infill_pattern", *LINKS, *LINKS["sparse_infill_density"],
              *LINKS["sparse_infill_line_width"], "locked_skin_infill_pattern",
              "locked_skeleton_infill_pattern", "infill_lock_depth", "skin_infill_depth")
CHILDREN = set(PARAMETERS) - set(LINKS) - {"sparse_infill_pattern"}


def table(output_root):
    # Keep the 2.9 write allowlist narrow. Do not import general 2.8 preset ownership.
    routes = SourceRoutes(version=VERSION)
    index = {}
    for k in PARAMETERS:
        entry = routes.parameter(k)
        if {r["section"] for r in entry["routes"]} != {"process"}:
            raise ValueError("ambiguous process owner for " + k)
        index[k] = {"definitions": [{"config_type": entry["config_type"]}],
                    "bundled_kinds": ["process"]}
    manager = ProjectFiles(output_root, index)
    manager.routes = routes
    return manager


def _stamp(plan):
    payload = json.dumps(plan, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf8")).hexdigest()


def _validate(manager, k, value):
    if k not in PARAMETERS or not isinstance(value, str):
        raise ValueError("expected an indexed infill name and string value")
    data = manager.routes.parameter(k)
    kind = data["config_type"]
    if kind != "coEnum":
        suffix = "%" if kind == "coPercent" else ""
        if not re.fullmatch(r"(?:0|[1-9]\d{0,5})(?:\.\d{1,6})?" + suffix, value):
            raise ValueError("use percent strings for density and nonnegative decimal mm for lengths")
    manager._validate_value(k, "", value)


def _same(a, b):
    if a == b:
        return True
    if not all(isinstance(v, str) and re.fullmatch(r"\d+(?:\.\d+)?%?", v) for v in (a, b)):
        return False
    return a.endswith("%") == b.endswith("%") and Decimal(a.rstrip("%")) == Decimal(b.rstrip("%"))


def _inspect(manager, path, object_id, part_id, scope):
    with zipfile.ZipFile(path) as z:
        digest = manager._hash_stream(z.fp)
        check_project(z)
        data = manager._read(z, "3D/3dmodel.model")
        if b"<!" in data or b"\x00" in data:
            raise ValueError("unsupported model declaration")
        model = ET.fromstring(data)
        versions = [node.text for node in model.findall("{*}metadata") if node.get("name") == "Application"]
        if versions != ["BambuStudio-" + VERSION]:
            raise ValueError("expected a Studio " + VERSION + " saved project")
    if scope not in ("global", "object", "part", "modifier"):
        raise ValueError("unsupported scope")
    if (scope == "global") != (object_id is None) or (scope in ("part", "modifier")) != (part_id is not None):
        raise ValueError("supply the exact object and part IDs for the requested scope")
    reading = manager.effective(path, object_id, part_id, list(PARAMETERS))
    if reading["missing_keys"]:
        raise ValueError("incomplete infill settings in this saved project")
    for key, value in reading["settings"].items():
        _validate(manager, key, value)
    return digest, reading


def infill_plan(output_root, path, updates, scope="global", object_id=None, part_id=None,
                policy="preserve_custom"):
    """Both explicit child values and a policy for implicit propagation are required inputs to the digest."""
    if policy not in ("preserve_custom", "studio"):
        raise ValueError("unknown linked value policy")
    if not isinstance(updates, dict) or not updates or not set(updates) <= set(PARAMETERS):
        raise ValueError("supply only infill updates")
    manager = table(output_root)
    path = manager._source(path)
    digest, reading = _inspect(manager, path, object_id, part_id, scope)
    before = reading["settings"]
    for key, value in updates.items():
        _validate(manager, key, value)
    expanded, propagation = {}, []
    for parent, children in LINKS.items():
        if parent not in updates or _same(before[parent], updates[parent]):
            continue
        expanded[parent] = updates[parent]
        for key in children:
            custom = not _same(before[parent], before[key])
            if key in updates:
                result, action = updates[key], "explicit_child_last"
            elif policy == "preserve_custom" and custom:
                result, action = before[key], "keep_different_child"
            else:
                result, action = updates[parent], "follow_parent"
            if not _same(before[key], result):
                expanded[key] = result
            propagation.append({"parent": parent, "key": key, "before": before[key],
                                "studio_would_set": updates[parent], "after": result, "action": action,
                                "previously_different": custom, "origin": reading["origins"][key]})
    for key in PARAMETERS:
        if key in updates and not _same(before[key], updates[key]):
            expanded[key] = updates[key]
    if not expanded:
        raise ValueError("no changed values")
    after = {**before, **expanded}
    locked = after["sparse_infill_pattern"] == "lockedzag" and Decimal(after["sparse_infill_density"][:-1]) > 0
    warnings = []
    if not locked and CHILDREN.intersection(updates):
        warnings.append("Locked Zag child values are stored but may be inactive for this pattern or density")
    if any(k.endswith("line_width") for k in expanded):
        warnings.append("Verify line widths against the selected nozzle and material before use")
    validation = manager.validate_updates(path, expanded, scope, object_id, part_id)
    if not validation["valid"]:
        raise ValueError(validation["errors"][0])
    verify_digest(digest, manager._hash(path))
    plan = {"schema": 1, "source_sha256": digest, "version": VERSION, "scope": scope,
            "object_id": object_id, "part_id": part_id, "policy": policy,
            "before": before, "after": after, "origins_before": reading["origins"],
            "writes": expanded, "propagation": propagation, "warnings": warnings + validation["warnings"],
            "locked_zag_with_fill": locked, "unresolved_scopes": reading["unresolved_scopes"],
            "source": manager.routes.data["source"]["commit"], "source_lines": "Tab.cpp:2155-2168",
            "native_slice_verified": False, "physical_verified": False}
    return {**plan, "plan_sha256": _stamp(plan)}


def create_infill_variant(output_root, path, updates, name, expected_plan_sha256, scope="global",
                          object_id=None, part_id=None, policy="preserve_custom"):
    plan = infill_plan(output_root, path, updates, scope, object_id, part_id, policy)
    verify_digest(expected_plan_sha256, plan["plan_sha256"])
    manager = table(output_root)
    created = manager.variant(path, name, plan["writes"], scope, object_id, part_id,
                              expected_sha256=plan["source_sha256"])
    reread = manager.effective(created["path"], object_id, part_id, list(PARAMETERS))
    if reread["settings"] != plan["after"]:
        raise ValueError("new copy does not match the preview, do not use it")
    return {**created, "plan": plan, "saved_values_verified": True, "origins": reread["origins"],
            "print_ready": False}
