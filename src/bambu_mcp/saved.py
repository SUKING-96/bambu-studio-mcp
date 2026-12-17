"""Saved-scope provenance and archive diffs, independent of native slicing."""
import hashlib
import json
import xml.etree.ElementTree as ET
import zipfile
from .special_scopes import read_special

MODEL = "Metadata/model_settings.config"
SPECIAL = ("metadata/layer_config_ranges.xml", "metadata/layer_heights_profile.txt")
# Bambu Studio bbs_3mf.cpp serializes the plate's curr_bed_type as bed_type.
# Preserve sequence strings as saved; they are not actual AMS slot mappings.
PLATE_KEYS = {
    "bed_type": "curr_bed_type", "print_sequence": "print_sequence", "spiral_mode": "spiral_mode",
    "first_layer_print_sequence": "first_layer_print_sequence",
    "other_layers_print_sequence": "other_layers_print_sequence",
    "other_layers_print_sequence_nums": "other_layers_print_sequence_nums",
}


class MissingScopeError(ValueError):
    """An explicit saved object/part target is absent, rather than ambiguous."""


class SavedProject:
    def __init__(self, project_files):
        self.files = project_files

    def tree(self, archive, names):
        name = names.get(MODEL.casefold())
        return ET.fromstring(self.files._read(archive, name)) if name else None

    @staticmethod
    def target(root, object_id, part_id=None):
        if object_id is None:
            raise ValueError("object scope requires an explicit existing object_id")
        if root is None:
            raise MissingScopeError("saved object scope tree is missing")
        objects = [n for n in root.findall("object") if n.get("id") == str(object_id)]
        if not objects: raise MissingScopeError("object_id missing")
        if len(objects) != 1: raise ValueError("object_id missing or ambiguous")
        if part_id is None: return objects[0]
        parts = [n for n in objects[0].findall("part") if n.get("id") == str(part_id)]
        if not parts: raise MissingScopeError("part_id missing")
        if len(parts) != 1: raise ValueError("part_id missing or ambiguous")
        return parts[0]

    @staticmethod
    def values(node):
        result = {}
        if node is not None:
            for item in node.findall("metadata"):
                key = item.get("key")
                if not key: continue
                if key in result: raise ValueError("duplicate scoped metadata key: " + key)
                result[key] = item.get("value")
        return result

    @staticmethod
    def plate_overrides(metadata):
        return {key: metadata[source] for source, key in PLATE_KEYS.items()
                if source in metadata and metadata[source] not in (None, "")}

    def effective(self, source, object_id=None, part_id=None, keys=None, plate_id=None):
        path = self.files._source(source)
        if part_id is not None and object_id is None: raise ValueError("part requires an object_id")
        with zipfile.ZipFile(path) as archive:
            names = self.files._members(archive)
            settings = self.files._settings(archive, names)
            origins = {k:{"scope":"global","object_id":None,"part_id":None} for k in settings}
            root = self.tree(archive, names)
            selection = {"object_id": object_id, "part_id": part_id}
            if plate_id is not None:
                if not isinstance(plate_id, str) or not plate_id.strip():
                    raise ValueError("plate_id must be the explicit saved plate id")
                matching = [p for p in root.findall("plate") if self.values(p).get("plater_id") == plate_id] if root is not None else []
                if len(matching) != 1:
                    raise MissingScopeError("saved plate id missing or ambiguous")
                plate = matching[0]
                if object_id is not None and not any(self.values(ref).get("object_id") == str(object_id)
                                                     for ref in plate.findall("model_instance")):
                    raise MissingScopeError("selected object is not a member of this plate")
                selection["plate_id"] = plate_id
                for key, value in self.plate_overrides(self.values(plate)).items():
                    settings[key] = value
                    origins[key] = {"scope": "plate", "plate_id": plate_id, "object_id": None, "part_id": None}
            for scope, obj, part in [("object",object_id,None),("part",object_id,part_id)]:
                if obj is None or (scope == "part" and part is None): continue
                node = self.target(root,obj,part)
                for key,value in self.values(node).items():
                    if key in self.files.index and key not in PLATE_KEYS.values():
                        settings[key] = value
                        origins[key] = {"scope":scope,"object_id":str(obj),"part_id":str(part) if part is not None else None}
            if keys is None: keys = ["printer_model","printer_settings_id","nozzle_diameter","curr_bed_type","filament_settings_id","layer_height","wall_loops","sparse_infill_density","enable_support"]
            if not isinstance(keys,list) or len(keys)>100 or any(not isinstance(k,str) for k in keys):
                raise ValueError("keys must contain at most 100 parameter names")
            unresolved = []
            if "metadata/layer_config_ranges.xml" in names: unresolved.append("height_range")
            if "metadata/layer_heights_profile.txt" in names: unresolved.append("variable_layer_height")
            if root is not None and any("modifier" in n.get("subtype", "").casefold() for n in root.iter("part")):
                unresolved.append("spatial_modifier_intersections")
            from .projects import layer_comparison
            return {"path":str(path),"settings":{k:settings[k] for k in keys if k in settings},
                    "layer_height_comparison":layer_comparison(settings),
                    "origins":{k:origins[k] for k in keys if k in origins},"missing_keys":[k for k in keys if k not in settings],
                    "selection":selection,"unresolved_scopes":unresolved,
                    "special_scopes":read_special(self.files,archive,names),
                    "final_slice_effective_values_verified":False,
                    "evidence":("saved_plate_object_part_overlay_before_slice_normalization_and_spatial_intersections"
                                if plate_id is not None else "saved_global_object_part_overlay_before_slice_normalization_and_spatial_intersections")}

    def structure(self, source):
        path = self.files._source(source)
        with zipfile.ZipFile(path) as archive:
            names = self.files._members(archive)
            root = self.tree(archive,names)
            objects, plates = [], []
            if root is not None:
                ids = set()
                for obj in root.findall("object"):
                    ident = obj.get("id")
                    if not ident or ident in ids: raise ValueError("object_id missing or ambiguous")
                    ids.add(ident)
                    parts, part_ids = [], set()
                    for part in obj.findall("part"):
                        pid = part.get("id")
                        if not pid or pid in part_ids: raise ValueError("part_id missing or ambiguous")
                        part_ids.add(pid)
                        parts.append({"part_id":pid,"subtype":part.get("subtype"),
                            "is_modifier":part.get("subtype")=="modifier_part",
                            "override_keys":[k for k in self.values(part) if k in self.files.index]})
                    objects.append({"object_id":ident,"parts":parts[:200],"part_count":len(parts),
                        "override_keys":[k for k in self.values(obj) if k in self.files.index]})
                for plate in root.findall("plate"):
                    metadata=self.values(plate)
                    plates.append({"plate_id":metadata.get("plater_id"),"name":metadata.get("plater_name"),
                        "overrides":self.plate_overrides(metadata),
                        "instance_count":len(plate.findall("model_instance")),
                        "instances":[self.values(n) for n in plate.findall("model_instance")][:200]})
            return {"path":str(path),"objects":objects[:200],"object_count":len(objects),"plates":plates[:100],
                "plate_count":len(plates),"truncated":len(objects)>200 or len(plates)>100 or any(o["part_count"]>200 for o in objects)
                or any(p["instance_count"]>200 for p in plates),
                "special_scope_files":[n for n in names if n in {"metadata/layer_config_ranges.xml","metadata/layer_heights_profile.txt"}],
                "special_scopes":read_special(self.files,archive,names),
                "live_selection_verified":False,"evidence":"saved_model_settings_not_live_selection_or_spatial_resolution"}

    def flattened(self, archive,names):
        settings=self.files._settings(archive,names)
        result={("global",None,None,k):v for k,v in settings.items()}
        root=self.tree(archive,names)
        if root is not None:
            for obj in root.findall("object"):
                for scope,node in [("object",obj),*[("part",p) for p in obj.findall("part")]]:
                    for key,value in self.values(node).items():
                        identity=(scope,obj.get("id"),node.get("id") if scope=="part" else None,key)
                        if identity in result: raise ValueError("duplicate object or part settings identity")
                        result[identity]=value
            # Object/part metadata already has individual records. Keep the remaining
            # XML semantics (including empty nodes and plate membership) independently.
            result[("structure",None,None,"model_settings_structure")] = self.structural(root)
        for name in SPECIAL:
            if name in names:
                data = self.files._read(archive,names[name])
                result[("special_file",None,None,name)] = {"bytes":len(data),"sha256":hashlib.sha256(data).hexdigest()}
        return result

    @staticmethod
    def structural(root):
        def encode(node, path):
            children = []
            for child in node:
                if child.tag == "metadata" and path in {(root.tag,"object"),(root.tag,"object","part")} and child.get("key"):
                    attrs = {k:v for k,v in child.attrib.items() if k not in {"key","value"}}
                    if not attrs and not list(child) and not (child.text or "").strip():
                        continue
                    children.append([child.tag,child.get("key"),attrs,(child.text or "").strip(),
                        [encode(n,path+(child.tag,n.tag)) for n in child]])
                else:
                    children.append(encode(child,path+(child.tag,)))
            return [node.tag,dict(sorted(node.attrib.items())),(node.text or "").strip(),children]
        return encode(root,(root.tag,))

    @staticmethod
    def display(key,value):
        encoded=json.dumps(value,ensure_ascii=False,sort_keys=True).encode("utf8")
        if "gcode" in key.casefold() or len(encoded)>2048:
            return {"bytes":len(encoded),"sha256":hashlib.sha256(encoded).hexdigest(),"value_omitted":True}
        return value

    def compare(self,source,target):
        first,second=self.files._source(source),self.files._source(target)
        before_hash,after_hash=self.files._hash(first),self.files._hash(second)
        with zipfile.ZipFile(first) as a,zipfile.ZipFile(second) as b:
            an,bn=self.files._members(a),self.files._members(b)
            av,bv=self.flattened(a,an),self.flattened(b,bn)
            changes=[]
            for identity in sorted(av.keys()|bv.keys(),key=lambda t:tuple("" if v is None else v for v in t)):
                if identity in av and identity in bv and av[identity]==bv[identity]: continue
                scope,obj,part,key=identity
                changes.append({"scope":scope,"object_id":obj,"part_id":part,"key":key,
                    "before":self.display(key,av.get(identity)),"after":self.display(key,bv.get(identity)),
                    "before_present":identity in av,"after_present":identity in bv})
            geometry=[]
            for name in sorted(n for n in an.keys()|bn.keys() if n.startswith("3d/")):
                if name not in an or name not in bn:
                    geometry.append(name)
                    continue
                # Stream hashes, keeping memory bounded for large mesh members.
                digests=[]
                for archive,members in [(a,an),(b,bn)]:
                    sha=hashlib.sha256()
                    with archive.open(members[name]) as stream:
                        for block in iter(lambda:stream.read(1024*1024),b""): sha.update(block)
                    digests.append(sha.hexdigest())
                if digests[0]!=digests[1]: geometry.append(name)
        if self.files._hash(first)!=before_hash or self.files._hash(second)!=after_hash:
            raise ValueError("project changed during comparison; re-read saved files")
        return {"source":str(first),"target":str(second),"source_sha256":before_hash,"target_sha256":after_hash,
                "changes":changes[:1000],"change_count":len(changes),"changes_truncated":len(changes)>1000,
                "geometry_unchanged":not geometry,"geometry_changed_entries":geometry,
                "evidence":"saved_configuration_and_geometry_difference_not_live_state_or_physical_quality"}
