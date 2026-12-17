"""Bounded saved candidates from BBS 3MF special members, never slice values.

Format evidence: BambuStudio f977235e6d736c4c0b650520ac5a5b72cbfe9244,
bbs_3mf.cpp:3092-3209,7971-8040. IDs index model.objects (1 based).
"""
import hashlib
import math
import re
import xml.etree.ElementTree as ET

MEMBERS = {"height_range":"metadata/layer_config_ranges.xml",
           "variable_layer_height":"metadata/layer_heights_profile.txt"}


def bounded(raw):
    data = raw.encode("utf8")
    return raw if len(data) <= 2048 else {"bytes":len(data),"sha256":hashlib.sha256(data).hexdigest(),"value_omitted":True}


def number(raw):
    # Accept a complete ASCII decimal/exponent literal, not Python's underscores
    # or Unicode digits and not atof's permissive numeric-prefix recovery.
    if not isinstance(raw,str) or not re.fullmatch(r"[ \t\r\n]*[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?[ \t\r\n]*",raw):
        raise ValueError("missing or malformed number")
    try:
        value = float(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError("missing or malformed number") from exc
    if not math.isfinite(value):
        raise ValueError("non-finite number")
    return value


def candidate(raw_id, seen):
    if not raw_id or not re.fullmatch(r"[1-9][0-9]*",raw_id):
        raise ValueError("missing or invalid model object index")
    ident = int(raw_id)
    if ident in seen:
        raise ValueError("duplicate model object index")
    seen.add(ident)
    return {"model_object_index":ident,"object_id":None,"object_binding_verified":False,
            "final_slice_effective_values_verified":False}


def ranges(data, index):
    root = ET.fromstring(data)
    if root.tag != "objects":
        raise ValueError("expected objects root")
    # Unsupported hierarchy or mixed content must not silently become an empty
    # candidate set or a partial option.text value. Whitespace formatting is OK.
    children = {"objects":"object","object":"range","range":"option","option":None}
    for node in root.iter():
        if node.tag not in children or (node.tag!="option" and (node.text or "").strip()):
            raise ValueError("unsupported XML hierarchy or mixed text")
        for child in node:
            if child.tag!=children[node.tag] or (child.tail or "").strip():
                raise ValueError("unsupported XML hierarchy or mixed text")
    objects, seen = [], set()
    range_count = option_count = emitted_ranges = emitted_options = 0
    truncated = False
    for obj in root.findall("object"):
        item = candidate(obj.get("id"),seen)
        saved_ranges, seen_ranges = [], set()
        for node in obj.findall("range"):
            low, high = number(node.get("min_z")), number(node.get("max_z"))
            if (low,high) in seen_ranges:
                raise ValueError("duplicate height range")
            seen_ranges.add((low,high))
            options, seen_keys = [], set()
            raw_omitted = False
            keep_range = len(objects)<200 and emitted_ranges<200
            count = 0
            for option in node.findall("option"):
                key = option.get("opt_key")
                if not key or key in seen_keys:
                    raise ValueError("missing or duplicate option key")
                seen_keys.add(key)
                count += 1
                option_count += 1
                if keep_range and emitted_options<1000:
                    raw_key, raw_value = bounded(key), bounded(option.text or "")
                    raw_omitted |= isinstance(raw_key,dict) or isinstance(raw_value,dict)
                    options.append({"key":raw_key,"raw_value":raw_value,"known_parameter":key in index})
                    emitted_options += 1
                else:
                    truncated = True
            range_count += 1
            if keep_range:
                raw_low,raw_high = bounded(node.get("min_z")),bounded(node.get("max_z"))
                raw_omitted |= isinstance(raw_low,dict) or isinstance(raw_high,dict)
                saved_ranges.append({"min_z":low,"max_z":high,"raw_min_z":raw_low,
                    "raw_max_z":raw_high,"options":options,"option_count":count,"truncated":len(options)<count or raw_omitted})
                truncated |= raw_omitted
                emitted_ranges += 1
            else:
                truncated = True
        item.update({"ranges":saved_ranges,"range_count":len(seen_ranges),"truncated":len(saved_ranges)<len(seen_ranges) or any(r["truncated"] for r in saved_ranges)})
        if len(objects)<200:
            objects.append(item)
        else:
            truncated = True
    return {"objects":objects,"object_count":len(seen),"range_count":range_count,"option_count":option_count,"truncated":truncated}


def profiles(data, index):
    objects, seen = [], set()
    point_count = emitted_points = 0
    truncated = False
    # Only remove the single final newline, matching the fixed importer.
    text = data.decode("utf-8-sig").removesuffix("\n")
    for line in text.split("\n") if text else []:
        match = re.fullmatch(r"object_id=([1-9][0-9]*)\|([^|]+)",line.rstrip("\r"))
        if not match:
            raise ValueError("malformed profile line")
        item = candidate(match[1],seen)
        values = match[2].split(";")
        if len(values)<4 or len(values)%2:
            raise ValueError("profile requires at least two z/height pairs")
        points = []
        raw_omitted = False
        count = len(values)//2
        for offset in range(0,len(values),2):
            z,h = number(values[offset]),number(values[offset+1])
            if len(objects)<200 and len(points)<200 and emitted_points<2000:
                raw_z,raw_height = bounded(values[offset]),bounded(values[offset+1])
                raw_omitted |= isinstance(raw_z,dict) or isinstance(raw_height,dict)
                points.append({"z":z,"height":h,"raw_z":raw_z,"raw_height":raw_height})
                emitted_points += 1
            else:
                truncated = True
        warnings = ["fixed exporter accepts two pairs; fixed importer requires more than two pairs"] if count==2 else []
        item.update({"points":points,"point_count":count,"native_import_shape_compatible":count>2,
            "warnings":warnings,"truncated":len(points)<count or raw_omitted})
        truncated |= raw_omitted
        point_count += count
        if len(objects)<200:
            objects.append(item)
        else:
            truncated = True
    return {"objects":objects,"object_count":len(seen),"point_count":point_count,"truncated":truncated}


def read_special(files, archive, names):
    result = {}
    for scope, member in MEMBERS.items():
        if member not in names:
            continue
        # Reuse ProjectFiles' archive/member limits; do not write or normalize.
        data = files._read(archive,names[member])
        try:
            parsed = (ranges if scope=="height_range" else profiles)(data,files.index)
        except (ValueError, ET.ParseError, UnicodeError) as exc:
            raise ValueError(scope+": "+str(exc)) from exc
        result[scope] = {"file":member,"bytes":len(data),"sha256":hashlib.sha256(data).hexdigest(),
            **parsed,"object_binding_verified":False,"final_slice_effective_values_verified":False,
            "evidence":"saved_candidates_model_objects_index_not_resource_object_id_or_slice_resolution"}
    return result
