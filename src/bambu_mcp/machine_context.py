"""Saved engineering context for Studio 2.9.2.65. Never consults a device."""
import re
import xml.etree.ElementTree as ET
import zipfile

from .native import strict_json
from .projects import ProjectFiles, SETTINGS, layer_comparison


def _count(value):
    if type(value) is int:
        return value if 1 <= value <= 256 else None
    if type(value) is str and re.fullmatch("[1-9][0-9]{0,2}", value):
        return int(value) if int(value) <= 256 else None
    return None


def _flag(value):
    if type(value) is bool:
        return value
    if type(value) is int and value in (0, 1):
        return bool(value)
    return {"0":False, "1":True}.get(value) if isinstance(value,str) else None


def _text(value):
    return value if (type(value) is str and 0 < len(value) <= 256
                     and all(ord(ch) >= 32 for ch in value)) else None


def _vector(settings, key, size):
    v = settings.get(key)
    if isinstance(v, list) and len(v) == size:
        return [_text(s) for s in v]
    return [None] * size


def _size(settings, key):
    value = settings.get(key)
    if not isinstance(value, list) or not 1 <= len(value) <= 256:
        raise ValueError("missing or excessive saved slots for " + key)
    return len(value)


def _variants(settings, count):
    names, owners = settings.get("filament_extruder_variant"), settings.get("filament_self_index")
    if (not isinstance(names, list) or not isinstance(owners, list) or len(names) != len(owners)
            or not 0 < len(names) <= 2048 or not all(_text(name) for name in names)):
        return None
    indices = [_count(number) for number in owners]
    if (None in indices or sorted(indices) != indices or set(indices) != set(range(1, count + 1))
            or len(set(zip(indices, names))) != len(names)):
        return None
    fields = {k:_vector(settings, k, len(names)) for k in
              ("filament_max_volumetric_speed", "nozzle_temperature_initial_layer",
               "nozzle_temperature", "filament_flow_ratio")}
    views = [[] for _ in range(count)]
    for i, (owner, variant) in enumerate(zip(indices, names)):
        views[owner - 1].append({"index":i+1, "name":variant, **{k:v[i] for k,v in fields.items()}})
    return views


def summarize(settings):
    """Keep the control's selectable states separate from filament and nozzle counts."""
    count = _size(settings, "nozzle_diameter")
    nmat = _size(settings, "filament_colour")
    capacities = settings.get("extruder_max_nozzle_count")
    capacities = ([_count(v) for v in capacities] if isinstance(capacities, list) and len(capacities) == count
                  else [None] * count)
    switchable = (True if any(v is not None and v > 1 for v in capacities)
                  else False if None not in capacities else None)
    fast = _flag(settings.get("support_fast_purge_mode"))
    if fast is True:
        options = ["Default", "Fast"]
    elif fast is False and switchable is True:
        options = ["Default", "Saving"]
    elif fast is False and switchable is False:
        options = []
    else:
        options = None
    vectors = {k:_vector(settings, k, count) for k in (
        "nozzle_diameter", "nozzle_volume_type", "extruder_type", "extruder_printable_area",
        "extruder_printable_height", "extruder_variant_list")}
    tools = [{"index":i+1, "max_nozzles":capacities[i], **{k:vs[i] for k,vs in vectors.items()}}
             for i in range(count)]
    groups = _variants(settings, nmat)
    mats = {k:_vector(settings, k, nmat) for k in ("filament_colour","filament_type","filament_settings_id",
                                                "filament_is_mixed","filament_mixed_components",
                                                "filament_mixed_sublayer_ratios")}
    materials = [{"index":i+1, "variants":groups[i] if groups is not None else None,
                  **{k:values[i] for k,values in mats.items()}} for i in range(nmat)]
    cautions = []
    if groups is None:
        cautions.append("Unresolved material-to-extruder variants. No implicit slot or flow selection.")
    if any(t["nozzle_volume_type"] is None or t["nozzle_diameter"] is None for t in tools):
        cautions.append("Incomplete nozzle vector. Check actual nozzle and saved project.")
    if any(_flag(m["filament_is_mixed"]) for m in materials):
        cautions.append("Virtual mixed materials can disable both plate sequence choices.")
    prime = _text(settings.get("prime_volume_mode"))
    if prime == "Saving":
        cautions.append("After a mode change read back the saved project. Prime volume fields can stay editable until reload.")
    if options is not None and prime and prime not in ["Default", *options]:
        cautions.append("Saved purge mode does not match the expected choices. Re-open and check Studio.")
    layer = layer_comparison(settings)
    if layer and layer["differs_from_name"]:
        cautions.append("The nominal layer height in the preset label differs from the saved value.")
    timings = {}
    for suffix in ("ams", "ams_lite", "n3f_s"):
        pair = [_text(settings.get(f"ams_filament_{mode}_time_{suffix}")) for mode in ("load", "unload")]
        if all(x is not None and re.fullmatch(r"[0-9]{1,6}(?:\.[0-9]{1,8})?", x) for x in pair):
            if any(float(x) > 0 for x in pair):
                timings[suffix] = {"load_seconds":pair[0], "unload_seconds":pair[1]}
    return {"printer_model":_text(settings.get("printer_model")),
            "printer_settings_id":_text(settings.get("printer_settings_id")),
            "print_settings_id":_text(settings.get("print_settings_id")),
            "global_plate_type":_text(settings.get("curr_bed_type")),
            "layer_height_comparison":layer, "extruders":tools, "materials":materials,
            "have_multiple_extruders":count>1, "allow_nozzle_switch_by_capacity":switchable,
            "handle_hotend_as_extruder":_flag(settings.get("handle_hotend_as_extruder")),
            "support_fast_purge_mode":fast, "saved_prime_volume_mode":prime,
            "predicted_purge_dialog_choices":options, "estimation_only_ams_times":timings,
            "saved_default_ams_type":_text(settings.get("default_ams_type")),
            "slot_mapping_verified":False, "physical_nozzles_verified":False, "ui_verified":False,
            "print_ready":False, "cautions":cautions,
            "limitations":["Each index is one-based inside its own list. A project filament is not an AMS slot.",
                           "The saved machine is not a connected printer. Per-extruder capacity is not actual inventory.",
                           "Timing pairs are estimates. Device profile support tables may take priority.",
                           "Use effective_settings for per-plate, object and part values."],
            "reference":"BambuStudio 7aff212e8ab491fb29065973e65de5e5fe0918b8 Tab.cpp 6416-6436,6523-6533 / Plater.cpp 4467-4472"}


def saved_machine_context(path):
    p = ProjectFiles._source(path)
    with zipfile.ZipFile(p) as z:
        names = ProjectFiles._members(z)
        if any(names.get(k.lower()) != k for k in ("3D/3dmodel.model", SETTINGS)):
            raise ValueError("expected saved Studio project members")
        model = ProjectFiles._read(z, "3D/3dmodel.model")
        if b"<!" in model or b"\x00" in model:
            raise ValueError("unsupported XML declarations")
        root = ET.fromstring(model)
        applications = [n.text for n in root.findall("{*}metadata") if n.get("name") == "Application"]
        if applications != ["BambuStudio-02.09.02.65"]:
            raise ValueError("machine context requires the audited Studio 02.09.02.65 project format")
        data = strict_json(ProjectFiles._read(z, SETTINGS))
        result = summarize(data)
        return {"path":str(p), "sha256":ProjectFiles._hash_stream(z.fp), "application":applications[0],
                "evidence":"saved_project_only", **result}
