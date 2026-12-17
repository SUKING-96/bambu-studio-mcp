"""Build two tiny, deterministic 3MF fixtures with Python's standard library.

These files teach the difference between a saved global and object-level value.
They have no printer profile, filament settings, toolpaths or machine commands.
Use the files for read-only inspection, not fabrication.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
from pathlib import Path
import zipfile

TYPES = """<?xml version="1.0" encoding="UTF-8"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
 <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
 <Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/>
 <Default Extension="config" ContentType="application/octet-stream"/>
</Types>
"""
RELS = """<?xml version="1.0" encoding="UTF-8"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
 <Relationship Target="/3D/3dmodel.model" Id="rel-1" Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/>
</Relationships>
"""


def model():
    # Two copies of the same 20 x 16 x 6 mm block, 8 mm apart.
    coords = [(0, 0, 0), (20, 0, 0), (20, 16, 0), (0, 16, 0),
              (0, 0, 6), (20, 0, 6), (20, 16, 6), (0, 16, 6)]
    faces = [(0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7),
             (0, 1, 5), (0, 5, 4), (1, 2, 6), (1, 6, 5),
             (2, 3, 7), (2, 7, 6), (3, 0, 4), (3, 4, 7)]
    vertices = "".join(f'<vertex x="{x}" y="{y}" z="{z}"/>' for x, y, z in coords)
    triangles = "".join(f'<triangle v1="{a}" v2="{b}" v3="{c}"/>' for a, b, c in faces)
    mesh = f'<mesh><vertices>{vertices}</vertices><triangles>{triangles}</triangles></mesh>'
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<model xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02" unit="millimeter" xml:lang="en-US">
 <resources>
  <object id="1" name="A" type="model">{mesh}</object>
  <object id="2" name="B" type="model">{mesh}</object>
 </resources>
 <build>
  <item objectid="1" transform="1 0 0 0 1 0 0 0 1 12 12 0"/>
  <item objectid="2" transform="1 0 0 0 1 0 0 0 1 40 12 0"/>
 </build>
</model>
"""


def make_fixture(global_walls, local_walls=3):
    project = {"print_settings_id": "0.20mm Demo", "layer_height": "0.16",
               "wall_loops": str(global_walls)}
    local = "" if local_walls is None else f'<metadata key="wall_loops" value="{local_walls}"/>'
    config = f"""<?xml version="1.0" encoding="UTF-8"?>
<config>
 <object id="1"><metadata key="name" value="A"/></object>
 <object id="2"><metadata key="name" value="B"/>{local}</object>
 <plate>
  <metadata key="plater_id" value="1"/>
  <model_instance><metadata key="object_id" value="1"/><metadata key="instance_id" value="0"/></model_instance>
  <model_instance><metadata key="object_id" value="2"/><metadata key="instance_id" value="0"/></model_instance>
 </plate>
</config>
"""
    parts = {"[Content_Types].xml": TYPES, "_rels/.rels": RELS,
             "3D/3dmodel.model": model(),
             "Metadata/project_settings.config": json.dumps(project, sort_keys=True, indent=2) + "\n",
             "Metadata/model_settings.config": config}
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_STORED) as z:
        for name, body in parts.items():
            info = zipfile.ZipInfo(name, (2026, 1, 1, 0, 0, 0))
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            z.writestr(info, body.encode("utf-8"))
    return out.getvalue()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path(__file__).resolve().parent)
    parser.add_argument("--check", action="store_true", help="Verify the two fixtures without writing")
    args = parser.parse_args()
    for name, walls in [("before.3mf", 2), ("after.3mf", 4)]:
        data = make_fixture(walls)
        path = args.output / name
        if path.exists() or args.check:
            if not path.is_file() or path.read_bytes() != data:
                raise SystemExit(f"Missing or different file: {path}. Preserving any existing file.")
        else:
            args.output.mkdir(parents=True, exist_ok=True)
            with path.open("xb") as f:
                f.write(data)
        print(name, hashlib.sha256(data).hexdigest())


if __name__ == "__main__":
    main()
