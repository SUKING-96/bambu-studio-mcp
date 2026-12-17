"""Generate an unsliced, deterministic 20 mm cube without exporting a user profile."""
from __future__ import annotations

import argparse
import hashlib
import io
import json
from pathlib import Path
import zipfile


def _model(body: str) -> str:
    return ('<?xml version="1.0" encoding="UTF-8"?>\n'
            '<model unit="millimeter" xml:lang="en-US" xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02" '
            'xmlns:BambuStudio="http://schemas.bambulab.com/package/2021" '
            'xmlns:p="http://schemas.microsoft.com/3dmanufacturing/production/2015/06" requiredextensions="p">\n'
            '<metadata name="BambuStudio:3mfVersion">1</metadata>\n' + body + '\n</model>\n')


def _relationship(target: str) -> str:
    return ('<?xml version="1.0" encoding="UTF-8"?>\n'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            f'<Relationship Target="{target}" Id="rel-1" '
            'Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/></Relationships>\n')


def _settings() -> dict:
    # References to system preset names. Deliberately no macros, profiles, account
    # data, thumbnails, job receipts or machine instructions.
    return {
        "name": "project_settings", "version": "02.08.04.57",
        "printer_model": "Bambu Lab A1", "printer_variant": "0.4",
        "printer_settings_id": "Bambu Lab A1 0.4 nozzle",
        "print_settings_id": "0.20mm Standard @BBL A1",
        "filament_settings_id": ["Bambu PLA Basic @BBL A1"], "filament_ids": ["GFA00"],
        "filament_colour": ["#FFFFFF"], "filament_map": ["1"], "filament_diameter": ["1.75"],
        "filament_type": ["PLA"], "filament_vendor": ["Bambu Lab"],
        "nozzle_diameter": ["0.4"], "curr_bed_type": "Textured PEI Plate",
        "printable_area": ["0x0", "256x0", "256x256", "0x256"], "printable_height": "256",
        "different_settings_to_system": ["layer_height", "", ""],
        "layer_height": "0.16", "enable_support": "0", "support_type": "tree(auto)",
        "wall_loops": "2", "sparse_infill_density": "15%",
    }


def cube_bytes() -> bytes:
    points = [(-1,-1,-1), (1,1,-1), (1,-1,-1), (-1,1,-1),
              (-1,-1,1), (1,-1,1), (1,1,1), (-1,1,1)]
    faces = [(0,1,2),(0,3,1),(4,5,6),(4,6,7),(0,2,5),(0,5,4),
             (2,1,6),(2,6,5),(1,3,7),(1,7,6),(3,0,4),(3,4,7)]
    vertices = "\n".join(f'<vertex x="{10*x}" y="{10*y}" z="{10*z}"/>' for x,y,z in points)
    triangles = "\n".join(f'<triangle v1="{a}" v2="{b}" v3="{c}"/>' for a,b,c in faces)
    mesh = _model(f"""<resources>
<object id="1" type="model" p:UUID="10000000-0000-4000-8000-000000000001"><mesh>
<vertices>{vertices}</vertices>
<triangles>{triangles}</triangles>
</mesh></object>
</resources><build/>""")
    assembly = _model("""<metadata name="Application">BambuStudio-02.08.04.57</metadata>
<resources><object id="2" type="model" p:UUID="20000000-0000-4000-8000-000000000002">
<components><component p:path="/3D/Objects/object_1.model" objectid="1"
p:UUID="30000000-0000-4000-8000-000000000003" transform="1 0 0 0 1 0 0 0 1 0 0 0"/></components>
</object></resources><build p:UUID="40000000-0000-4000-8000-000000000004">
<item objectid="2" p:UUID="50000000-0000-4000-8000-000000000005"
transform="1 0 0 0 1 0 0 0 1 128 128 10" printable="1"/></build>""")
    model_config = """<?xml version="1.0" encoding="UTF-8"?>
<config><object id="2">
<metadata key="name" value="cube-20mm"/><metadata key="extruder" value="1"/>
<metadata face_count="12"/>
<part id="1" subtype="normal_part" uuid="60000000-0000-4000-8000-000000000006">
<metadata key="name" value="cube-20mm"/>
<metadata key="matrix" value="1 0 0 0 0 1 0 0 0 0 1 0 0 0 0 1"/>
<mesh_stat face_count="12" edges_fixed="0" degenerate_facets="0" facets_removed="0" facets_reversed="0" backwards_edges="0"/>
</part></object><plate>
<metadata key="plater_id" value="1"/><metadata key="locked" value="false"/>
<model_instance><metadata key="object_id" value="2"/><metadata key="instance_id" value="0"/>
<metadata key="identify_id" value="1"/></model_instance>
</plate></config>
"""
    types = """<?xml version="1.0" encoding="UTF-8"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
<Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/>
<Default Extension="config" ContentType="application/octet-stream"/>
</Types>
"""
    members = {
        "[Content_Types].xml": types,
        "_rels/.rels": _relationship("/3D/3dmodel.model"),
        "3D/3dmodel.model": assembly,
        "3D/_rels/3dmodel.model.rels": _relationship("/3D/Objects/object_1.model"),
        "3D/Objects/object_1.model": mesh,
        "Metadata/model_settings.config": model_config,
        "Metadata/project_settings.config": json.dumps(_settings(), sort_keys=True, indent=2) + "\n",
    }
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w", compression=zipfile.ZIP_STORED) as archive:
        for name, text in members.items():
            info = zipfile.ZipInfo(name, date_time=(2020,1,1,0,0,0))
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            archive.writestr(info, text.encode("utf8"))
    return stream.getvalue()


def write_cube(path: Path) -> str:
    if path.suffix.casefold() != ".3mf" or path.name.lower().endswith(".gcode.3mf"):
        raise ValueError("choose a new unsliced .3mf filename")
    data = cube_bytes()
    with path.open("xb") as out:
        out.write(data)
    return hashlib.sha256(data).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path, help="new file, never overwritten")
    path = parser.parse_args().path
    try:
        print(write_cube(path))
    except (OSError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
