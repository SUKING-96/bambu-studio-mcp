"""Compare saved command sequences without sending, interpreting or returning raw G-code."""
from __future__ import annotations

import hashlib
from pathlib import Path
import unicodedata
import zipfile

from .slices import inspect_slice, FEATURE_ANNOTATION, MAX_GCODE_BYTES, MAX_LINE_BYTES
from .projects import ProjectFiles

MOTIONS = frozenset({b"G0", b"G1", b"G2", b"G3", b"G00", b"G01", b"G02", b"G03"})
TRACKED = MOTIONS | {b"M204", b"M205", b"M106", b"M107", b"M104", b"M109", b"M140", b"M190"}


class Sequence:
    def __init__(self):
        self.digest = hashlib.sha256()
        self.count = 0

    def update(self, cmd):
        self.digest.update(cmd)
        self.digest.update(b"\n")
        self.count += 1

    def report(self):
        return {"lines":self.count, "sha256":self.digest.hexdigest()}


def signatures(stream, expected_sha256):
    raw_digest = hashlib.sha256()
    size = 0
    current = "unlabelled"
    all_lines, moves = Sequence(), Sequence()
    regions, types = {}, {}
    while True:
        raw = stream.readline(MAX_LINE_BYTES+1)
        if not raw:
            break
        size += len(raw)
        if size > MAX_GCODE_BYTES or len(raw)>MAX_LINE_BYTES:
            raise ValueError("toolpath byte limit exceeded")
        raw_digest.update(raw)
        line = raw.removeprefix(b"\xef\xbb\xbf") if size == len(raw) else raw
        if line.startswith(b";"):
            marker = FEATURE_ANNOTATION.fullmatch(line.decode("utf-8-sig", errors="replace").rstrip("\r\n"))
            if marker:
                kind, label = marker.groups()
                if (not 1 <= len(label.strip()) <= 128 or
                        any(unicodedata.category(ch) in ("Cc","Cf") for ch in label)):
                    raise ValueError("invalid feature label")
                current = kind + ":" + label.strip()
        cmd = line.split(b";",1)[0].strip()
        if not cmd:
            continue
        token = cmd.split(None,1)[0].upper()
        all_lines.update(cmd)
        if token in TRACKED:
            types.setdefault(token.decode("ascii"),Sequence()).update(cmd)
        if token in MOTIONS:
            moves.update(cmd)
            regions.setdefault(current,Sequence()).update(cmd)
            if len(regions)>65:
                raise ValueError("unexpected number of labelled regions")
    if raw_digest.hexdigest() != expected_sha256:
        raise ValueError("toolpath changed after initial inspection")
    if not moves.count:
        raise ValueError("no recognized motion lines")
    return {"commands":all_lines.report(), "motions":moves.report(),
            "by_opcode":{k:v.report() for k,v in types.items()},
            "by_feature":{k:v.report() for k,v in regions.items()}}


def single(path, plate):
    if type(plate) is not int or plate < 1:
        raise ValueError("an explicit positive plate index is required")
    inspection = inspect_slice(path, plate, 1)
    if inspection["issues"] or len(inspection["plates"]) != 1:
        raise ValueError("ambiguous toolpath or unsupported archive")
    item = inspection["plates"][0]
    if not item["toolpath"]:
        raise ValueError("ambiguous toolpath or unsupported archive")
    links = item["checks"]
    if any(v is False for v in links.values()):
        raise ValueError("toolpath checksum, declared layer count or Z check failed")
    file = Path(inspection["path"])
    target = item["toolpath"]
    if file.suffix.lower() == ".gcode":
        with file.open("rb") as stream:
            analysis = signatures(stream,target["sha256"])
    else:
        with zipfile.ZipFile(file) as archive:
            ProjectFiles._members(archive)
            with archive.open(item["gcode_member"]) as stream:
                analysis = signatures(stream,target["sha256"])
    if ProjectFiles._hash(file) != inspection["sha256"]:
        raise ValueError("archive changed during comparison")
    return {"path":str(file), "plate":plate, "sha256":inspection["sha256"],
            "checks":links, "all_checks_verified":not item["issues"] and all(v is True for v in links.values()),
            "layer_count":target["layer_count"], "warnings":item["warnings"][:20],
            "issues":item["issues"], "generator":target["header"].get("generator"),
            "estimated_seconds":item["estimated_total_seconds"], "estimated_g":item["estimated_weight_g"],
            "saved_settings":inspection["saved_settings"], **analysis}


def compare_toolpaths(source, target, source_plate=1, target_plate=1):
    a,b = single(source,source_plate),single(target,target_plate)

    def differences(bucket):
        left,right = a[bucket],b[bucket]
        return [{"key":k, "before_lines":left.get(k,{}).get("lines",0),
                 "after_lines":right.get(k,{}).get("lines",0)}
                for k in sorted(set(left)|set(right)) if left.get(k)!=right.get(k)]

    settings = sorted(k for k in set(a["saved_settings"])|set(b["saved_settings"])
                      if a["saved_settings"].get(k)!=b["saved_settings"].get(k))
    if any(ProjectFiles._hash(Path(r["path"])) != r["sha256"] for r in (a,b)):
        raise ValueError("slice changed between reads")
    return {"source":a, "target":b, "commands_equal":a["commands"]==b["commands"],
            "motions_equal":a["motions"]==b["motions"], "changed_feature_motion":differences("by_feature"),
            "changed_opcode_sequences":differences("by_opcode"), "different_basic_settings":settings,
            "physical_verified":False, "print_ready":False, "hardware_commands":0,
            "interpretation":"Nonblank lines before semicolon comments, trimmed at both ends. Motion means standalone G0-G3 opcode tokens only.",
            "limitations":["Features use the last FEATURE or TYPE annotation. Not a reconstruction of extrusion.",
                           "Command equality does not imply identical material, firmware or physical outcome.",
                           "Changed feed rates or parameters may alter motion lines without changing geometric routes.",
                           "Basic settings do not cover all overrides. Estimated times and weight are not measurements."]}
