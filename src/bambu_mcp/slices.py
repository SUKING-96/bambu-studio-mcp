"""Inspect exported toolpaths and metadata. Nothing here executes G-code."""
import hashlib
import json
import math
from pathlib import Path
import re
import unicodedata
import xml.etree.ElementTree as ET
import zipfile
from .projects import ProjectFiles

MAX_GCODE_BYTES = 128 * 1024 * 1024
MAX_LINE_BYTES = 1024 * 1024
NUMBER = r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?"
PLATE_NAME = re.compile(r"metadata/plate_([1-9]\d*)\.gcode$")
FEATURE_ANNOTATION = re.compile(r"; *(FEATURE|TYPE):(.*)")


def finite(text):
    if text is None or not re.fullmatch(NUMBER, str(text).strip()): return None
    value = float(text)
    return value if math.isfinite(value) else None


def seconds(text):
    parts = re.fullmatch(r"\s*(?:(\d+)d\s*)?(?:(\d+)h\s*)?(?:(\d+)m\s*)?(?:(\d+)s\s*)?", text or "")
    if not parts or not any(v is not None for v in parts.groups()): return None
    return sum(int(v or 0)*scale for v, scale in zip(parts.groups(), [86400, 3600, 60, 1]))


def _annotation_half_unit(value):
    """Half a unit of the sixth significant digit in Studio's %g comments."""
    if not 0 < value < 1000:
        return 0.0
    return 0.5 * 10.0 ** (math.floor(math.log10(value)) - 5)


def scan_gcode(stream, layer_limit):
    sha, md5 = hashlib.sha256(), hashlib.md5()
    consumed, count, pending_z = 0, 0, None
    first_z = last_z = maximum_z = None
    minimum_h = maximum_h = None
    non_increasing, mismatch = 0, 0
    header_z_token, generator_count, z_count = "", 0, 0
    rounded_layers = 0
    sample, header = [], {}
    feature_entries = {}
    feature_totals = {kind: {"all": 0, "before_first_recognized_layer": 0,
                             "first_recognized_layer": 0} for kind in ("FEATURE", "TYPE")}
    while True:
        raw = stream.readline(MAX_LINE_BYTES + 1)
        if not raw: break
        consumed += len(raw)
        if consumed > MAX_GCODE_BYTES or len(raw) > MAX_LINE_BYTES:
            raise ValueError("G-code exceeds byte or line limit; no partial acceptance")
        sha.update(raw)
        md5.update(raw)
        line = raw.decode("utf-8-sig", errors="replace").rstrip("\r\n")
        if line.startswith("; BambuStudio "):
            generator_count += 1
            header["generator"] = line[2:]
        elif line.startswith("; total layer number:"):
            value = line.split(":", 1)[1].strip()
            header["declared_layer_count"] = int(value) if value.isdigit() else None
        elif line.startswith("; max_z_height:"):
            z_count += 1
            header_z_token = line.split(":", 1)[1].strip()
            header["max_z_height_mm"] = finite(header_z_token)
        elif line.startswith("; model printing time:"):
            match = re.fullmatch(r"; model printing time: (.*?); total estimated time: (.*)", line)
            if match:
                header["model_printing_seconds"] = seconds(match[1])
                header["total_estimated_seconds"] = seconds(match[2])
        elif line.startswith("; total filament "):
            match = re.fullmatch(r"; total filament (length|weight|volume) \[([^]]+)\]\s*:\s*(.{0,1000})", line)
            if match:
                # Preserve the producer's units, including any source ambiguity.
                header["filament_"+match[1]+"_reported"] = {"value": match[3], "unit": match[2]}
        match_z = re.fullmatch(r"; Z_HEIGHT: ("+NUMBER+r")", line)
        match_h = re.fullmatch(r"; LAYER_HEIGHT: ("+NUMBER+r")", line)
        if pending_z is not None and match_h:
            z, height = pending_z, finite(match_h[1])
            if height is None: raise ValueError("non-finite layer height")
            count += 1
            if first_z is None: first_z = z
            if last_z is not None:
                non_increasing += int(z <= last_z)
                error = abs((z-last_z)-height)
                if z > last_z and error > 0.00001:
                    # 7aff212e GCode.cpp:5031-5035 prints Z, previous Z and height
                    # independently with %g. Do not apply to arbitrary generators.
                    budget = sum(_annotation_half_unit(v) for v in (z,last_z,height))
                    if (header.get("generator") == "BambuStudio 02.09.02.65"
                            and 0 < last_z < z < 1000 and 0 < height < 10 and error <= budget + 1e-12):
                        rounded_layers += 1
                    else:
                        mismatch += 1
            last_z, maximum_z = z, max(maximum_z if maximum_z is not None else z, z)
            minimum_h = min(minimum_h if minimum_h is not None else height, height)
            maximum_h = max(maximum_h if maximum_h is not None else height, height)
            if len(sample) < layer_limit:
                sample.append({"layer": count, "z_mm": z, "height_mm": height})
        pending_z = finite(match_z[1]) if match_z else None
        annotation = FEATURE_ANNOTATION.fullmatch(line)
        if annotation:
            kind, raw_label = annotation.groups()
            if any(unicodedata.category(c) in {"Cc", "Cf"} for c in raw_label):
                raise ValueError("feature annotation label contains a control character")
            label = raw_label.strip(" ")
            if not 1 <= len(label) <= 128:
                raise ValueError("feature annotation label must contain 1..128 characters; no truncation")
            key = (kind, label)
            if key not in feature_entries:
                if len(feature_entries) >= 64:
                    raise ValueError("feature annotations exceed 64 unique kind/label pairs; no truncation")
                feature_entries[key] = {"kind": kind, "label": label, "all": 0,
                                        "before_first_recognized_layer": 0, "first_recognized_layer": 0}
            phase = ("before_first_recognized_layer" if count == 0 else
                     "first_recognized_layer" if count == 1 else None)
            for bucket in (feature_entries[key], feature_totals[kind]):
                bucket["all"] += 1
                if phase: bucket[phase] += 1
    studio_29 = generator_count == 1 and header.get("generator") == "BambuStudio 02.09.02.65"
    if not studio_29:
        mismatch += rounded_layers
        rounded_layers = 0
    precision = {"studio_29_two_decimal_max_z": bool(studio_29 and z_count == 1
                  and re.fullmatch(r"\d{1,3}\.\d{2}", header_z_token)),
                 "maximum_z_declarations": z_count, "generator_declarations": generator_count,
                 "layer_rounding_count": rounded_layers}
    return {"bytes": consumed, "sha256": sha.hexdigest(), "md5": md5.hexdigest(),
            "annotation_precision": precision,
            "layer_count": count, "first_z_mm": first_z, "last_z_mm": last_z,
            "max_z_mm": maximum_z, "min_layer_height_mm": minimum_h, "max_layer_height_mm": maximum_h,
            "non_increasing_z_steps": non_increasing, "height_annotation_mismatches": mismatch,
            "layers_sample": sample, "sample_truncated": count > len(sample), "header": header,
            "feature_annotations": {"entries": list(feature_entries.values()), "totals": feature_totals,
                "scope": "whole_gcode_not_per_object",
                "evidence": "annotation_occurrences_not_extrusion_or_physical_quality",
                "first_layer_definition": "first_recognized_Z_HEIGHT_LAYER_HEIGHT_pair"}}


def _metadata(archive, names):
    name = names.get("metadata/slice_info.config")
    if not name: return {}
    root = ET.fromstring(ProjectFiles._read(archive, name))
    result = {}
    for plate in root.findall("plate"):
        data = {n.get("key"): n.get("value") for n in plate.findall("metadata")}
        index = data.get("index", "")
        if not re.fullmatch(r"[1-9]\d*", index): raise ValueError("invalid plate index in slice metadata")
        index = int(index)
        if index in result: raise ValueError("duplicate plate index in slice metadata")
        warnings,materials=plate.findall('warning'),plate.findall('filament')
        if len(warnings)>200 or len(materials)>200:
            raise ValueError('slice metadata exceeds 200 warnings or materials per plate; no silent truncation')
        result[index] = {"metadata": data, "warnings": [dict(n.attrib) for n in warnings],
                         "materials": [dict(n.attrib) for n in materials]}
    if len(result) > 100: raise ValueError("slice metadata exceeds 100 plates")
    return result


def _plate(index, toolpath, metadata, expected_md5=None):
    header = toolpath["header"] if toolpath else {}
    precision = dict(toolpath.get("annotation_precision", {})) if toolpath else {}
    z_match = None
    if toolpath and toolpath["max_z_mm"] is not None and header.get("max_z_height_mm") is not None:
        # GCode.cpp:2671 uses std::fixed << std::setprecision(2). A midpoint
        # remains ambiguous, so do not silently accept a 0.005 mm boundary.
        delta = abs(toolpath["max_z_mm"] - header["max_z_height_mm"])
        rounded = (precision.get("studio_29_two_decimal_max_z") is True and
                   0 < toolpath["max_z_mm"] < 1000 and header["max_z_height_mm"] > 0
                   and 0.0001 < delta < 0.005 - 1e-10)
        z_match = delta <= 0.0001 or rounded
        if precision.get("maximum_z_declarations", 1) != 1 or precision.get("generator_declarations", 1) > 1:
            z_match = False
        precision.update(z_delta_mm=round(delta, 10), z_matches_by_studio_rounding=rounded and z_match)
    checks = {
        "declared_layer_count_matches": (toolpath["layer_count"] == header["declared_layer_count"]
            if toolpath and header.get("declared_layer_count") is not None else None),
        "md5_matches": toolpath["md5"] == expected_md5 if toolpath and expected_md5 else None,
        "z_matches_header": z_match,
    }
    issues = [name for name, passed in checks.items() if passed is False]
    if toolpath is None: issues.append("missing_toolpath")
    elif toolpath["layer_count"] == 0: issues.append("no_recognized_layer_pairs")
    elif toolpath["height_annotation_mismatches"]: issues.append("layer_height_annotations_need_review")
    if toolpath and toolpath["non_increasing_z_steps"]:
        issues.append("Z_resets_or_non_increasing_steps_review_sequential_objects_or_custom_code")
    prediction = finite(metadata.get("metadata", {}).get("prediction"))
    return {"index": index, "toolpath": toolpath, "checks": checks, "issues": issues,
            "annotation_precision": precision,
            "estimated_total_seconds": prediction if prediction is not None else header.get("total_estimated_seconds"),
            "estimated_weight_g": finite(metadata.get("metadata", {}).get("weight")),
            "metadata": metadata.get("metadata", {}), "warnings": metadata.get("warnings", []),
            "materials": metadata.get("materials", []), "estimates_are_not_measurements": True}


def _inspect_slice(source, plate_index=None, layer_limit=50):
    path = Path(source)
    if not path.is_absolute() or not path.is_file() or path.suffix.casefold() not in {".3mf", ".gcode"}:
        raise ValueError("source must be an existing absolute .3mf or .gcode path")
    if plate_index is not None and (type(plate_index) is not int or plate_index < 1):
        raise ValueError("plate_index must be a positive 1-based integer")
    if type(layer_limit) is not int or not 1 <= layer_limit <= 500:
        raise ValueError("layer_limit must be 1..500")
    path = path.resolve()
    original_digest=ProjectFiles._hash(path)
    plates, settings, unmapped = [], {}, []
    if path.suffix.casefold() == ".gcode":
        if path.stat().st_size > MAX_GCODE_BYTES: raise ValueError("G-code exceeds byte limit")
        if plate_index not in {None, 1}: raise ValueError("plate index not found")
        with path.open("rb") as stream: plates = [_plate(1, scan_gcode(stream, layer_limit), {})]
    else:
        with zipfile.ZipFile(path) as archive:
            names = ProjectFiles._members(archive)
            meta = _metadata(archive, names)
            members = {}
            for folded, name in names.items():
                match = PLATE_NAME.fullmatch(folded)
                if match: members[int(match[1])] = name
                elif folded.endswith((".gcode", ".bgcode")): unmapped.append(name)
            indices = sorted(set(meta) | set(members))
            if len(indices) > 100: raise ValueError("archive exceeds 100 plates")
            if plate_index is not None:
                if plate_index not in indices: raise ValueError("plate index not found")
                indices = [plate_index]
            for index in indices:
                name = members.get(index)
                toolpath, expected_md5 = None, None
                if name:
                    if archive.getinfo(name).file_size > MAX_GCODE_BYTES: raise ValueError("G-code exceeds byte limit")
                    with archive.open(name) as stream: toolpath = scan_gcode(stream, layer_limit)
                    checksum = names.get(name.casefold()+".md5")
                    if checksum:
                        value = ProjectFiles._read(archive, checksum).decode("ascii").strip()
                        if not re.fullmatch(r"[a-fA-F0-9]{32}", value): raise ValueError("invalid G-code MD5 metadata")
                        expected_md5 = value.casefold()
                plate = _plate(index, toolpath, meta.get(index, {}), expected_md5)
                plate["gcode_member"] = name
                plates.append(plate)
            settings_name = names.get("metadata/project_settings.config")
            if settings_name:
                data = json.loads(ProjectFiles._read(archive, settings_name).decode("utf-8-sig"))
                if not isinstance(data, dict): raise ValueError("project settings must be a JSON object")
                keys = ["printer_model", "printer_settings_id", "nozzle_diameter", "curr_bed_type", "filament_settings_id", "filament_type", "layer_height", "initial_layer_print_height", "print_sequence"]
                settings = {k: data[k] for k in keys if k in data}
    issues = ["no_recognized_sliced_toolpath"] if not any(p["toolpath"] for p in plates) else []
    if unmapped: issues.append("unmapped_or_binary_toolpaths_not_parsed")
    if ProjectFiles._hash(path)!=original_digest: raise ValueError('slice changed during inspection; re-read export')
    return {"path": str(path), "sha256": original_digest, "plates": plates,
            "contains_sliced_toolpath": any(p["toolpath"] for p in plates),
            "saved_settings": settings, "unmapped_toolpaths": unmapped, "issues": issues,
            "evidence": "exported_file_metadata_and_layer_comments_not_execution_or_physical_quality",
            "physical_verified": False, "print_ready": False}


def inspect_slice(source,plate_index=None,layer_limit=50):
    try: return _inspect_slice(source,plate_index,layer_limit)
    except (zipfile.BadZipFile,ET.ParseError,UnicodeError) as exc:
        raise ValueError('invalid or corrupt slice archive/metadata: '+str(exc)) from exc
