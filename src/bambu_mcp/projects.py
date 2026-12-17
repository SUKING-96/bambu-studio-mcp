"""Read saved 3MF metadata; create new local parameter variants."""
from pathlib import Path
from pathlib import PurePosixPath
from .routes import SourceRoutes
import hashlib
import json
import math
import re
import shutil
import xml.etree.ElementTree as ET
import zipfile

SETTINGS = "Metadata/project_settings.config"
MODEL_SETTINGS = "Metadata/model_settings.config"
MAX_METADATA = 8 * 1024 * 1024
ALLOWED_TYPES = {"coFloat", "coFloats", "coInt", "coInts", "coBool", "coBools",
                 "coPercent", "coPercents", "coFloatOrPercent", "coFloatsOrPercents", "coEnum", "coEnums"}
# Fixed Bambu commit f977235e6d736c4c0b650520ac5a5b72cbfe9244,
# PrintConfig.cpp:7663-7708. Other filament vectors have one value per material.
FILAMENT_VARIANT_KEYS = frozenset("""
    filament_flow_ratio filament_max_volumetric_speed filament_ramming_volumetric_speed
    filament_pre_cooling_temperature filament_ramming_travel_time
    filament_ramming_volumetric_speed_nc filament_pre_cooling_temperature_nc filament_ramming_travel_time_nc
    filament_extruder_variant filament_retraction_length filament_retract_length_nc
    filament_z_hop filament_z_hop_types filament_retract_restart_extra
    filament_retraction_speed filament_deretraction_speed filament_retraction_minimum_travel
    filament_retract_when_changing_layer filament_wipe filament_wipe_distance
    filament_retract_before_wipe filament_long_retractions_when_cut
    filament_retraction_distances_when_cut long_retractions_when_ec retraction_distances_when_ec
    nozzle_temperature_initial_layer nozzle_temperature filament_flush_volumetric_speed
    filament_flush_temp filament_flush_temp_fast filament_enable_overhang_speed
    filament_bridge_speed filament_overhang_1_4_speed filament_overhang_2_4_speed
    filament_overhang_3_4_speed filament_overhang_4_4_speed filament_overhang_totally_speed
    override_process_overhang_speed volumetric_speed_coefficients filament_adaptive_volumetric_speed
    filament_preheat_temperature_delta filament_cooling_before_tower slow_down_min_speed
""".split())
# PresetBundle.cpp:s_project_options, applied directly at line 4023, outside presets.
PROJECT_ONLY_KEYS = frozenset("""
    flush_volumes_vector flush_volumes_matrix filament_colour filament_colour_type
    filament_multi_colour wipe_tower_x wipe_tower_y wipe_tower_rotation_angle curr_bed_type
    flush_multiplier flush_multiplier_fast nozzle_volume_type filament_map_mode filament_map
    filament_volume_map filament_nozzle_map extruder_nozzle_stats extruder_nozzle_stats_new
    prime_volume_mode enable_filament_dynamic_map filament_is_mixed filament_mixed_components
    filament_mixed_sublayer_ratios filament_mixed_gradient filament_mixed_gradient_range
    filament_mixed_gradient_curve filament_mixed_gradient_per_part has_filament_switcher
""".split())
# Fixed Preset.cpp option-list entries lacking literal UI routes and unique sample
# appearances in this version's index. Ownership must not depend on sample coverage.
UNROUTED_PRESET_OWNERS = {
    **dict.fromkeys(("apply_scarf_seam_on_circles", "enforce_support_layers", "mmu_segmented_region_max_width",
                     "ooze_prevention", "raft_expansion"), "process"),
    **dict.fromkeys(("host_type", "printhost_authorization_type", "printhost_ssl_ignore_revoke",
                     "wrapping_detection_layers"), "machine"),
}


def layer_comparison(settings):
    """Report the text in the process label separately from the saved layer field."""
    label = settings.get("print_settings_id")
    value = settings.get("layer_height")
    if not isinstance(label, str) or not isinstance(value, (float, int, str)) or isinstance(value, bool):
        return None
    match = re.match(r"^\s*(?:\*\s*)?(\d+(?:\.\d+)?)\s*mm\b", label, re.I)
    try:
        actual = float(value)
    except (TypeError, ValueError):
        return None
    if not match or not math.isfinite(actual) or actual <= 0:
        return None
    hint = float(match[1])
    if not math.isfinite(hint):
        return None
    return {"preset_name": label, "nominal_mm_from_name": hint, "saved_mm": actual,
            "differs_from_name": not math.isclose(hint, actual, abs_tol=1e-8),
            "meaning": "saved setting only, before first layer, height ranges and slicing"}


class ProjectFiles:
    def __init__(self, output_root, parameter_index):
        # Preserve the final path component so a junction cannot be resolved away before validation.
        self.output_root = Path(output_root).absolute()
        self.index = parameter_index
        self.routes = SourceRoutes()

    def effective(self, source, object_id=None, part_id=None, keys=None, plate_id=None):
        from .saved import SavedProject
        return SavedProject(self).effective(source, object_id, part_id, keys, plate_id)

    def compare(self, source, target):
        from .saved import SavedProject
        return SavedProject(self).compare(source, target)

    def structure(self, source):
        from .saved import SavedProject
        return SavedProject(self).structure(source)

    def validate_updates(self, source, updates, scope="global", object_id=None, part_id=None):
        path = self._source(source)
        try:
            with zipfile.ZipFile(path) as archive:
                names = self._members(archive)
                settings = self._settings(archive,names)
                _, changes = self._prepare(archive,names,settings,updates,scope,object_id,part_id)
                overrides, linked = self._overrides(archive,names)
            warnings = []
            if linked or any(n.casefold().endswith((".gcode", ".bgcode")) for n in names.values()):
                warnings.append("sliced source: validation does not update old toolpaths; export unsliced project before creating a variant")
            if scope == "global" and any(o["key"] in updates for o in overrides):
                warnings.append("existing local overrides may supersede updated global values")
            if scope != "global": warnings.append("local scope still requires native load/slice and spatial verification")
            return {"valid":True,"changes":changes,"errors":[],"warnings":warnings,
                    "source_schema_version":self.routes.data["target_version"],"hardware_compatibility_verified":False}
        except ValueError as exc:
            return {"valid":False,"errors":[str(exc)],"warnings":[],"hardware_compatibility_verified":False}

    def _prepare(self, archive, names, settings, updates, scope, object_id, part_id):
        from .saved import SavedProject, MODEL
        if not isinstance(updates,dict) or not 1 <= len(updates) <= 64:
            raise ValueError("updates must contain 1..64 parameters")
        if scope not in {"global","object","part","modifier"}: raise ValueError("unsupported scope")
        if scope == "global" and (object_id is not None or part_id is not None):
            raise ValueError("global scope must not have object or part IDs")
        if scope == "object" and part_id is not None: raise ValueError("object scope must not have a part_id")
        if scope in {"part","modifier"} and part_id is None: raise ValueError("part scope requires part_id")
        saved=SavedProject(self)
        root=node=None
        local={}
        if scope != "global":
            root=saved.tree(archive,names)
            node=saved.target(root,object_id,part_id)
            local=saved.values(node)
            if scope in {"part", "modifier"}:
                modifier = node.get("subtype") == "modifier_part"
                if modifier != (scope == "modifier"):
                    raise ValueError("part/modifier scope does not match saved subtype")
        changes=[]
        for key,value in updates.items():
            if key not in self.index or key not in settings or "gcode" in key.casefold():
                raise ValueError("unknown, absent or G-code parameter: "+str(key))
            if scope != "global" and key not in self.routes.data["scopes"][scope]:
                raise ValueError("parameter not supported in requested scope: "+key)
            self._validate_value(key,settings[key],value)
            if scope == "global":
                changes.append({"key":key,"before":settings[key],"after":value})
                settings[key]=value
            else:
                if isinstance(value,list):
                    if len(value)!=1: raise ValueError("multi-value local serialization requires native UI verification")
                    serialized=value[0]
                else: serialized=value
                serialized=("1" if serialized else "0") if isinstance(serialized,bool) else str(serialized)
                inherited = saved.values(saved.target(root,object_id)).get(key,settings[key]) if part_id is not None else settings[key]
                changes.append({"scope":scope,"object_id":str(object_id),"part_id":str(part_id) if part_id is not None else None,
                    "key":key,"before":local.get(key,inherited),"after":serialized,"inherited_before":key not in local})
                child=next((n for n in node.findall("metadata") if n.get("key")==key),None)
                if child is None: child=ET.SubElement(node,"metadata",{"key":key})
                child.set("value",serialized)
        if scope == "global":
            self._track_preset_differences(settings, changes)
            return {names[SETTINGS.casefold()]:json.dumps(settings,ensure_ascii=False,indent=2).encode("utf8")},changes
        return {names[MODEL.casefold()]:ET.tostring(root,encoding="utf-8",xml_declaration=True)},changes

    def _track_preset_differences(self, settings, changes):
        """Keep global edits through the native preset merge; never infer owner from vector length."""
        changes = [c for c in changes if c["key"] not in PROJECT_ONLY_KEYS]
        if not changes:
            return
        key = "different_settings_to_system"
        if key not in settings and not any(k in settings for k in (
                "print_settings_id", "printer_settings_id", "filament_colour")):
            return  # Metadata-only archives have no native combined-preset layout to track.
        colours = settings.get("filament_colour")
        if not isinstance(colours, list) or not colours or any(not isinstance(v, str) for v in colours):
            raise ValueError("preset dirty tracking requires an unambiguous filament_colour array")
        count = len(colours)
        identities = settings.get("filament_settings_id")
        if identities is not None and (not isinstance(identities, list) or len(identities) > count
                                       or any(not isinstance(v, str) for v in identities)):
            raise ValueError("filament preset identities do not match the material count")
        dirty = settings.get(key, [])
        if not isinstance(dirty, list) or len(dirty) > count + 2 or any(not isinstance(v, str) for v in dirty):
            raise ValueError("invalid preset dirty mask layout")
        # Only plain option identifiers are serialized here. Preserve existing bytes;
        # unfamiliar C-style quoting/escaping requires native handling instead of guessing.
        if any(any(not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", item)
                   for item in value.split(";") if item) for value in dirty):
            raise ValueError("unsupported preset dirty mask syntax")
        dirty = [*dirty, *([""] * (count + 2 - len(dirty)))]
        # PresetBundle.cpp:3753-3779,3869-3898,3987-4009:
        # process, each material, machine. Native loading pads missing trailing masks.
        for change in changes:
            parameter = change["key"]
            kinds = self.index[parameter].get("bundled_kinds", [])
            if parameter in {"first_layer_sequence_choice", "other_layers_sequence_choice"}:
                raise ValueError("preset ownership is missing or ambiguous: " + parameter)
            sections = {r["section"] for r in self.routes.data["parameters"].get(parameter, {}).get("routes", [])}
            # Sample appearances are incomplete and can cross preset families.
            # These unique fixed-source Tab families were checked against Preset.cpp
            # option lists, excluding project-only controls above.
            if sections:
                owner = {"process": "process", "filament": "filament", "printer": "machine"}.get(
                    next(iter(sections)) if len(sections) == 1 and self.routes.data["target_version"] == "02.08.04.57" else None)
                if self.routes.data["target_version"] == "02.09.02.65" and sections == {"process"}:
                    from .infill import PARAMETERS
                    if parameter in PARAMETERS and kinds == ["process"]:
                        owner = "process"
            else:
                owner = UNROUTED_PRESET_OWNERS.get(parameter) if self.routes.data["target_version"] == "02.08.04.57" else None
                if owner is None:
                    owner = kinds[0] if isinstance(kinds, list) and len(kinds) == 1 else None
            if owner not in {"process", "filament", "machine"}:
                raise ValueError("preset ownership is missing or ambiguous: " + parameter)
            if owner == "process":
                slots = [0]
            elif owner == "machine":
                slots = [count + 1]
            else:
                slots = self._changed_filament_slots(settings, parameter, change["before"], change["after"], count)
            if change["before"] == change["after"]:
                # Reapplying a broken offline value is not an observed value change.
                # Do not silently pin unrelated material presets or claim persistence.
                if any(parameter not in dirty[s].split(";") for s in (slots or range(1, count + 1))):
                    raise ValueError("unchanged value is not tracked by preset dirty metadata; verify natively: " + parameter)
                continue
            for slot in slots:
                if parameter not in dirty[slot].split(";"):
                    dirty[slot] += ("" if not dirty[slot] or dirty[slot].endswith(";") else ";") + parameter
        settings[key] = dirty

    @staticmethod
    def _changed_filament_slots(settings, key, before, after, count):
        if not isinstance(before, list):
            return range(1, count + 1)  # Native scalar filament options are copied to every material.
        mapping = list(range(1, count + 1))
        if "extruder_variant_list" in settings and key in FILAMENT_VARIANT_KEYS:
            variants = settings.get("filament_extruder_variant")
            indices = settings.get("filament_self_index", mapping)
            if (not isinstance(variants, list) or len(variants) < count or
                    any(not isinstance(v, str) or not v for v in variants) or
                    not isinstance(settings["extruder_variant_list"], list) or not settings["extruder_variant_list"] or
                    any(not isinstance(v, str) or not v for v in settings["extruder_variant_list"]) or
                    not isinstance(indices, list) or len(indices) != len(variants)):
                raise ValueError("filament variant mapping is missing or inconsistent")
            if len(variants) > count:
                mapping = []
                for value in indices:
                    if type(value) is int:
                        material = value
                    elif isinstance(value, str) and re.fullmatch(r"[1-9][0-9]*", value):
                        material = int(value)
                    else:
                        raise ValueError("invalid filament variant material index")
                    mapping.append(material)
                # The loader splits contiguous, ordered blocks at each material's first index.
                # PresetBundle.cpp:3794-3827,3958-3967; reject layouts it cannot safely identify.
                if mapping != sorted(mapping) or set(mapping) != set(range(1, count + 1)):
                    raise ValueError("ambiguous filament variant material mapping")
        if len(before) != len(mapping):
            raise ValueError("filament vector shape has no verified material/variant mapping: " + key)
        return sorted({mapping[i] for i, (old, new) in enumerate(zip(before, after)) if old != new})

    def inspect(self, source, keys=None):
        path = self._source(source)
        with zipfile.ZipFile(path) as archive:
            names = self._members(archive)
            settings = self._settings(archive, names)
            overrides, linked_gcode = self._overrides(archive, names)
            sliced = linked_gcode or any(n.casefold().endswith((".gcode", ".bgcode")) for n in names.values())
            if keys is not None and (not isinstance(keys, list) or len(keys) > 100 or any(not isinstance(k, str) for k in keys)):
                raise ValueError("keys must be a list of at most 100 parameter names")
            selected = keys if keys is not None else ["printer_model", "nozzle_diameter", "curr_bed_type", "filament_type", "filament_settings_id", "print_settings_id", "layer_height", "wall_loops", "sparse_infill_density", "enable_support"]
            return {"path": str(path), "bytes": path.stat().st_size, "entry_count": len(names),
                    "sha256": self._hash_stream(archive.fp), "layer_height_comparison": layer_comparison(settings),
                    "settings": {k: settings[k] for k in selected if k in settings},
                    "missing_keys": [k for k in selected if k not in settings], "settings_keys": sorted(settings)[:1500],
                    "object_overrides": overrides[:200], "object_override_count": len(overrides),
                    "contains_sliced_toolpath": bool(sliced),
                    "has_layer_overrides": "metadata/layer_config_ranges.xml" in names or "metadata/layer_heights_profile.txt" in names,
                    "evidence": "saved_project_not_unsaved_live_state"}

    def variant(self, source, name, updates, scope="global", object_id=None, part_id=None, *, expected_sha256=None):
        if not isinstance(name, str) or not re.fullmatch(r'[^\x00-\x1f<>:"/\\|?*]{1,100}\.3mf', name, re.IGNORECASE):
            raise ValueError("name must be a plain new .3mf filename")
        reserved = {"CON", "PRN", "AUX", "NUL", *[f"COM{i}" for i in range(1, 10)], *[f"LPT{i}" for i in range(1, 10)]}
        if name.split('.')[0].upper() in reserved:
            raise ValueError("reserved Windows filename")
        if not isinstance(updates, dict) or not 1 <= len(updates) <= 64:
            raise ValueError("updates must contain 1..64 parameters")
        path = self._source(source)
        with zipfile.ZipFile(path) as archive:
            names = self._members(archive)
            settings = self._settings(archive, names)
            overrides, linked_gcode = self._overrides(archive, names)
            if linked_gcode or any(n.casefold().endswith((".gcode", ".bgcode")) for n in names.values()):
                raise ValueError("sliced source: export an unsliced project before creating parameter variants")
            source_digest = self._hash_stream(archive.fp)
            if expected_sha256 is not None and source_digest != expected_sha256:
                raise ValueError("source changed after preview")
            replacements,changes=self._prepare(archive,names,settings,updates,scope,object_id,part_id)
            if self.output_root.is_symlink() or self.output_root.is_junction():
                raise ValueError("output root must not be a filesystem link")
            self.output_root.mkdir(parents=True, exist_ok=True)
            destination = self.output_root / name
            try:
                stream = destination.open("xb")
            except FileExistsError as exc:
                raise ValueError("output already exists; choose a new name") from exc
            try:
                with stream, zipfile.ZipFile(stream, "w") as output:
                    for item in archive.infolist():
                        if item.filename in replacements:
                            output.writestr(item,replacements[item.filename])
                        else:
                            with archive.open(item) as incoming, output.open(item, "w", force_zip64=True) as outgoing:
                                shutil.copyfileobj(incoming, outgoing, length=1024*1024)
                if self._hash_stream(archive.fp) != source_digest:
                    raise ValueError("source changed while copying; new variant discarded")
            except Exception:
                destination.unlink(missing_ok=True)  # only the new file exclusively created by this call
                raise
        return {"path": str(destination), "changes": changes,
                "sha256": self._hash(destination), "source_sha256": source_digest,
                "native_acceptance": False, "object_override_count": len(overrides),
                "scope": scope, "object_id": object_id, "part_id": part_id,
                "validation": "saved_shape_literal_enum_scope_and_numeric_bounds_not_full_Bambu_runtime_validation",
                "next_step": "Open the new copy in Studio, confirm machine/material/scope and overrides, re-slice and inspect native preview before printing"}

    @staticmethod
    def _source(source):
        path = Path(source)
        if not path.is_absolute() or path.suffix.casefold() != ".3mf" or not path.is_file():
            raise ValueError("source must be an existing absolute .3mf path")
        return path.resolve()

    @staticmethod
    def _members(archive):
        members = archive.infolist()
        if len(members) > 10000 or sum(m.file_size for m in members) > 2 * 1024**3:
            raise ValueError("archive exceeds entry/expanded-size limit")
        names = {}
        for member in members:
            name = member.filename.replace("\\", "/")
            if name.startswith("/") or ":" in name or ".." in PurePosixPath(name).parts or member.flag_bits & 1:
                raise ValueError("unsafe or encrypted archive member")
            if name.casefold() in names:
                raise ValueError("duplicate archive member")
            names[name.casefold()] = member.filename
        return names

    @staticmethod
    def _read(archive, name):
        if archive.getinfo(name).file_size > MAX_METADATA:
            raise ValueError("metadata exceeds 8 MiB")
        return archive.read(name)

    def _settings(self, archive, names):
        name = names.get(SETTINGS.casefold())
        if not name:
            raise ValueError("Bambu project_settings.config is missing; this may be a generic 3MF")
        data = json.loads(self._read(archive, name).decode("utf-8-sig"))
        if not isinstance(data, dict): raise ValueError("project settings must be a JSON object")
        return data

    def _overrides(self, archive, names):
        name = names.get(MODEL_SETTINGS.casefold())
        if not name: return [], False
        root = ET.fromstring(self._read(archive, name))
        linked_gcode = any(m.get("key") == "gcode_file" and m.get("value") for m in root.iter("metadata"))
        overrides = []
        for obj in root.iter("object"):
            for scope, part in [("object", obj), *[("part", p) for p in obj.findall("part")]]:
                for node in part.findall("metadata"):
                    if node.get("key") in self.index:
                        overrides.append({"scope": scope, "object_id": obj.get("id"),
                                          "part_id": part.get("id") if scope == "part" else None,
                                          "key": node.get("key"), "value": node.get("value")})
        return overrides, bool(linked_gcode)

    def _validate_value(self, key, old, value):
        definition = next(iter(self.index[key].get("definitions", [])), {})
        original_kind = definition.get("config_type", "")
        nullable = original_kind.endswith("Nullable")
        kind = original_kind.removesuffix("Nullable")
        if kind not in ALLOWED_TYPES:
            raise ValueError("only numeric, boolean and enum parameters can be varied: " + key)
        if type(value) is not type(old) or isinstance(value, dict):
            raise ValueError("JSON value shape differs from saved parameter: " + key)
        values = value if isinstance(value, list) else [value]
        if isinstance(old, list) and (len(old) != len(value) or any(type(a) is not type(b) for a, b in zip(old, value))):
            raise ValueError("array length/types must preserve material/tool mapping")
        for item in values:
            if not isinstance(item, (str, int, float, bool)) or (isinstance(item, str) and (len(item) > 256 or any(ord(c) < 32 for c in item))):
                raise ValueError("invalid parameter value")
            if nullable and item == "nil": continue
            if kind in {"coEnum", "coEnums"}:
                if not isinstance(item, str) or not item: raise ValueError("enum value must be a nonempty string")
                choices=self.routes.data["parameters"].get(key,{}).get("enum_values",[])
                if not choices or item not in choices: raise ValueError("enum value not in fixed source choices: "+key)
                continue
            if kind in {"coBool", "coBools"}:
                if item not in ["0", "1", False, True]: raise ValueError("boolean must use saved 0/1 format")
                continue
            raw = str(item)
            if kind in {"coFloatOrPercent", "coFloatsOrPercents", "coPercent", "coPercents"}: raw = raw.removesuffix("%")
            try: number = float(raw)
            except ValueError as exc: raise ValueError("numeric parameter contains non-number") from exc
            if not math.isfinite(number) or (kind in {"coInt", "coInts"} and not number.is_integer()):
                raise ValueError("parameter requires a finite number/integer")
            bounds = definition.get("schema_bounds_not_recommended_settings", {})
            for side in ["min", "max"]:
                bound = str(bounds.get(side + "_expression", bounds.get(side,self.routes.data["parameters"].get(key,{}).get("bounds",{}).get(side,""))))
                if re.fullmatch(r"-?\d+(\.\d+)?", bound):
                    if (side == "min" and number < float(bound)) or (side == "max" and number > float(bound)):
                        raise ValueError("parameter outside literal schema boundary; this is not a material recommendation")

    @staticmethod
    def _hash(path):
        digest = hashlib.sha256()
        with path.open("rb") as stream:
            for block in iter(lambda: stream.read(1024*1024), b""):
                digest.update(block)
        return digest.hexdigest()

    @staticmethod
    def _hash_stream(stream):
        position = stream.tell()
        digest = hashlib.sha256()
        try:
            stream.seek(0)
            for block in iter(lambda: stream.read(1024*1024), b""):
                digest.update(block)
        finally:
            stream.seek(position)
        return digest.hexdigest()
