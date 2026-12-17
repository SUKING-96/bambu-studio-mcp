"""Inspect Studio's four triangle annotation channels and edit whole faces in copies.

BambuStudio 7aff212e8ab491fb29065973e65de5e5fe0918b8:
Format/bbs_3mf.cpp:333-336, Model.hpp:723-732, Model.cpp:4706-4752,
TriangleSelector.cpp:2086-2129. A one-character annotation is not generally
a whole face: low bits encode subdivision, high bits the material or state.
"""
from __future__ import annotations

from collections import Counter
import hashlib
import re
import shutil
import xml.etree.ElementTree as ET
import zipfile

from .native import checked_root, check_project, verify_digest
from .projects import ProjectFiles


CHANNELS = ("paint_supports", "paint_seam", "paint_fuzzy_skin", "paint_color")
MAIN = "3D/3dmodel.model"
MAX_MODEL_BYTES = 32 * 1024 * 1024
MAX_TOTAL = 128 * 1024 * 1024
MAX_TREE = 1024 * 1024
MAX_TARGETS = 4096
CORE = "{http://schemas.microsoft.com/3dmanufacturing/core/2015/02}"
PRODUCTION = "{http://schemas.microsoft.com/3dmanufacturing/production/2015/06}"


def decode_states(code):
    """Count leaves, not area. Read the native reversed nibble stream iteratively."""
    if not isinstance(code, str) or not 0 < len(code) <= MAX_TREE or not re.fullmatch(r"[0-9A-F]+", code):
        raise ValueError("invalid or oversized native paint encoding")
    values = Counter()
    stack = [0]
    digits = (int(c, 16) for c in reversed(code))
    for nibble in digits:
        if not stack:
            raise ValueError("extra data after paint tree")
        depth = stack.pop()
        split, state = nibble & 3, nibble >> 2
        if split:
            if depth >= 64 or (split != 3 and state == 3):
                raise ValueError("unsupported paint subdivision")
            stack.extend([depth + 1] * (split + 1))
            continue
        if state == 3:
            for extension in digits:
                state += extension
                if state > 127:
                    raise ValueError("paint state out of range")
                if extension != 15:
                    break
            else:
                raise ValueError("incomplete extended paint state")
        values[state] += 1
    if stack:
        raise ValueError("incomplete paint subdivision")
    return values


def encode_state(value):
    if type(value) is not int or not 1 <= value <= 127:
        raise ValueError("paint state must be 1..127")
    if value < 3:
        return f"{value * 4:X}"
    count, residual = divmod(value - 3, 15)
    return f"{residual:X}" + "F" * count + "C"


def model_xml(archive, member):
    if archive.getinfo(member).file_size > MAX_MODEL_BYTES:
        raise ValueError("mesh XML exceeds 32 MiB")
    data = archive.read(member)
    if b"<!DOCTYPE" in data.upper() or b"\0" in data:
        raise ValueError("unsupported model XML")
    doc = ET.fromstring(data)
    if doc.tag != CORE + "model":
        raise ValueError("not a supported 3MF model namespace")
    return data, doc


def mesh_objects(doc):
    for obj in doc.findall(f"{CORE}resources/{CORE}object"):
        mesh = obj.find(CORE + "mesh")
        if mesh is not None:
            yield obj.get("id"), mesh


def _geometry(mesh):
    digest = hashlib.sha256()
    vertices = mesh.findall(f"{CORE}vertices/{CORE}vertex")
    triangles = mesh.findall(f"{CORE}triangles/{CORE}triangle")
    for items, attrs in ((vertices, ("x", "y", "z")), (triangles, ("v1", "v2", "v3"))):
        for elem in items:
            values = [elem.get(k) for k in attrs]
            if None in values:
                raise ValueError("incomplete mesh geometry")
            digest.update((" ".join(values) + "\n").encode("utf8"))
    return len(vertices), triangles, digest.hexdigest()


def _summary(mesh, limit):
    vertex_count, triangles, geometry = _geometry(mesh)
    channels = {}
    for key in CHANNELS:
        total, split, indices = 0, 0, []
        digest, counts = hashlib.sha256(), Counter()
        for i, tri in enumerate(triangles):
            value = tri.get(key)
            if not value:
                continue
            states = decode_states(value)
            split += int(sum(states.values()) > 1)
            total += 1
            counts.update(states)
            if len(indices) < limit:
                indices.append(i)
            digest.update(f"{i}={value}\n".encode("ascii"))
        channels[key] = {"annotated_faces": total, "split_faces": split, "indices": indices,
                         "truncated": total > len(indices), "leaf_states": dict(sorted(counts.items())),
                         "sha256": digest.hexdigest() if total else None}
    return {"vertices": vertex_count, "faces": len(triangles), "geometry_sha256": geometry,
            "channels": channels}


def inspect_paint(source, limit=24):
    if type(limit) is not int or not 0 <= limit <= 128:
        raise ValueError("limit must be 0..128")
    path = ProjectFiles._source(source)
    meshes, totals = [], Counter()
    with zipfile.ZipFile(path) as archive:
        digest = ProjectFiles._hash_stream(archive.fp)
        names = ProjectFiles._members(archive)
        members = [name for key, name in names.items() if key.startswith("3d/") and key.endswith(".model")]
        if sum(archive.getinfo(name).file_size for name in members) > MAX_TOTAL:
            raise ValueError("combined mesh XML exceeds 128 MiB")
        for member in members:
            _, document = model_xml(archive, member)
            for identity, mesh in mesh_objects(document):
                if len(meshes) >= 128:
                    raise ValueError("over 128 mesh objects")
                summary = _summary(mesh, limit)
                meshes.append({"member": member, "mesh_id": identity, **summary})
                totals.update({key: row["annotated_faces"] for key, row in summary["channels"].items()})
        if digest != ProjectFiles._hash_stream(archive.fp) or digest != ProjectFiles._hash(path):
            raise ValueError("project changed during inspection")
    if not meshes:
        raise ValueError("no supported saved meshes")
    return {"path": str(path), "sha256": digest, "meshes": meshes, "annotated_faces": dict(totals),
            "face_index_base": 0, "leaf_counts_are_not_area": True,
            "state_legend": {"paint_supports": ["none", "enforce", "block"],
                             "paint_seam": ["none", "enforce", "block"],
                             "paint_fuzzy_skin": ["none", "enable"],
                             "paint_color": "1-based project material number, not an AMS slot"},
            "evidence": "saved_triangle_annotations_only", "print_ready": False}


def _rewrite(data, triangles, indices, channel, new, replace):
    # Keep namespaces, whitespace, p:UUID and Bambu extensions byte-for-byte.
    # Restrict to canonical Studio flat triangle rows, then reparse and prove
    # all semantic attributes, including the unedited channels, are unchanged.
    if b"<!" in data or b"\x00" in data:
        raise ValueError("only canonical Studio triangle XML can be edited")
    target = channel.encode("ascii")
    rx = re.compile(rb'\s+' + target + rb'="[0-9A-F]*"')
    cursor = changes = 0

    def rewrite(match):
        nonlocal cursor, changes
        i = cursor
        cursor += 1
        row = match.group(0)
        if i not in indices:
            return row
        original = triangles[i].get(channel, "")
        if original == new:
            return row
        if original and not replace:
            raise ValueError("existing paint would be replaced; inspect first and explicitly set replace")
        if original:
            decode_states(original)
        changes += 1
        row = rx.sub(b"", row)
        if new:
            row = row[:-2] + b" " + target + b'="' + new.encode("ascii") + b'"/>'
        return row

    edited = re.sub(rb'<triangle\s[^<>]*/>', rewrite, data)
    if cursor != len(triangles) or not changes:
        raise ValueError("no changes or unsupported triangle syntax")
    after = ET.fromstring(edited)
    meshes = list(mesh_objects(after))
    after_rows = meshes[0][1].findall(f"{CORE}triangles/{CORE}triangle")
    if len(after_rows) != len(triangles):
        raise ValueError("unexpected face count after paint")
    for i, (before, result) in enumerate(zip(triangles, after_rows)):
        expected = dict(before.attrib)
        if i in indices:
            if new:
                expected[channel] = new
            else:
                expected.pop(channel, None)
        if result.attrib != expected:
            raise ValueError("unexpected triangle change")
    return edited, changes


def paint_faces(output_root, source, expected_sha256, name, member, mesh_id, faces,
                channel, state, replace=False):
    """Write unambiguous complete saved facets only, to an exclusive new 3MF."""
    if (not isinstance(name, str) or not re.fullmatch(r"[a-zA-Z0-9_\-\u4e00-\u9fff]{1,80}\.3mf", name)
            or re.match(r"(?i:aux|con|nul|prn|com\d|lpt\d)\.", name)):
        raise ValueError("choose a new plain .3mf project name")
    if type(replace) is not bool or channel not in CHANNELS or type(state) is not int or state < 0:
        raise ValueError("invalid channel, state or replacement flag")
    if not isinstance(faces, list) or not 1 <= len(faces) <= MAX_TARGETS or not all(
            type(i) is int and 0 <= i for i in faces) or len(set(faces)) != len(faces):
        raise ValueError("select 1..4096 unique zero-based integer faces")
    if not isinstance(member, str) or not re.fullmatch(r"3D/Objects/[^/\\:]+\.model", member):
        raise ValueError("specify a single Studio mesh member")
    source_path = ProjectFiles._source(source)
    with zipfile.ZipFile(source_path) as archive:
        digest = ProjectFiles._hash_stream(archive.fp)
        verify_digest(expected_sha256, digest)
        settings = check_project(archive)
        materials = settings.get("filament_settings_id")
        if not isinstance(materials, list) or not materials:
            raise ValueError("no saved material list")
        if state > (len(materials) if channel == "paint_color" else 1 if channel == "paint_fuzzy_skin" else 2):
            raise ValueError("no such material or channel state")
        if member not in archive.namelist():
            raise ValueError("mesh member missing")
        _, main = model_xml(archive, MAIN)
        refs = [obj.get("id") for obj in main.findall(f"{CORE}resources/{CORE}object")
                for component in obj.findall(f"{CORE}components/{CORE}component")
                if component.get(PRODUCTION + "path", "").lstrip("/") == member
                and component.get("objectid") == mesh_id]
        if len(refs) != 1 or sum(node.get("objectid") == refs[0] for node in
                                 main.findall(f"{CORE}build/{CORE}item")) != 1:
            raise ValueError("ambiguous component or shared mesh; split instances in Studio first")
        data, document = model_xml(archive, member)
        objects = list(mesh_objects(document))
        if len(objects) != 1 or objects[0][0] != mesh_id:
            raise ValueError("mesh id must select the only mesh in the member")
        mesh = objects[0][1]
        _, rows, geometry = _geometry(mesh)
        if max(faces) >= len(rows):
            raise ValueError("face index is outside this mesh")
        new_value = encode_state(state) if state else ""
        altered, changed = _rewrite(data, rows, set(faces), channel, new_value, replace)
        destination = checked_root(output_root) / name
        try:
            file = destination.open("xb")
        except FileExistsError as err:
            raise ValueError("output already exists") from err
        try:
            with file, zipfile.ZipFile(file, "w") as out:
                for entry in archive.infolist():
                    if entry.filename == member:
                        out.writestr(entry, altered)
                    else:
                        with archive.open(entry) as incoming, out.open(entry, "w") as outgoing:
                            shutil.copyfileobj(incoming, outgoing, length=1024 * 1024)
            verify_digest(digest, ProjectFiles._hash_stream(archive.fp))
            verify_digest(digest, ProjectFiles._hash(source_path))
            with zipfile.ZipFile(destination) as result:
                written, doc = model_xml(result, member)
                if written != altered or geometry != _geometry(next(mesh_objects(doc))[1])[2]:
                    raise ValueError("written geometry verification failed")
        except Exception:
            destination.unlink(missing_ok=True)
            raise
    return {"path": str(destination), "sha256": ProjectFiles._hash(destination),
            "source_sha256": digest, "mesh_id": mesh_id, "member": member, "geometry_sha256": geometry,
            "changed_faces": changed, "channel": channel, "state": state,
            "operation": "whole_face_annotation_copy", "thumbnails_stale": True,
            "native_acceptance": False, "print_ready": False, "hardware_commands": 0}
