"""Read the two bundled fixtures through the installed MCP server, without a printer.

Run from a virtual environment in which bambu-studio-local-mcp is installed.
The client starts a read-only local stdio server and only requests file metadata.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
from pathlib import Path
import sys

from mcp import Client
from mcp.client.stdio import StdioServerParameters

HERE = Path(__file__).resolve().parent
CHECKSUMS = {
    "before.3mf": "88fe0ed2c80e2903eaa42fec064d5792fb1781e02900e2a45d5e15014c39cc63",
    "after.3mf": "8eb46ff86461191e530307244beb20d79b407e06638feea94c718b37ead52264",
}


def check(ok, message):
    if not ok:
        raise ValueError(message)


def verify_fixtures():
    for name, wanted in CHECKSUMS.items():
        path = HERE / name
        check(not path.is_symlink() and path.is_file() and path.stat().st_size < 16384, name)
        check(hashlib.sha256(path.read_bytes()).hexdigest() == wanted,
              f"{name} differs from the bundled demo. Use a clean copy.")


async def run():
    verify_fixtures()
    env = {k: v for k, v in os.environ.items() if k.upper() in {
        "PATH", "SYSTEMROOT", "WINDIR", "PROGRAMFILES", "LOCALAPPDATA",
        "USERPROFILE", "HOME", "TMP", "TEMP", "APPDATA", "COMSPEC",
    }}
    env.update(PYTHONUTF8="1", PYTHONIOENCODING="utf-8", PYTHONDONTWRITEBYTECODE="1")
    params = StdioServerParameters(
        command=sys.executable,
        args=["-I", "-B", "-m", "bambu_mcp.server", "--mode", "read-only"],
        cwd=str(HERE), env=env,
    )
    names = {"bambu_inspect_project", "bambu_compare_projects",
             "bambu_project_structure", "bambu_effective_settings"}
    before, after = [str(HERE / name) for name in CHECKSUMS]
    results = {"scope": "saved settings only", "objects": {}}
    async with Client(params, read_timeout_seconds=120) as client:
        tools = (await client.list_tools()).tools
        check(names.issubset({tool.name for tool in tools}), "Required file tools missing")

        async def call(tool, **args):
            check(tool in names, "Tool outside the read-only demo")
            response = await client.call_tool(tool, args)
            check(not response.is_error, f"{tool} failed. Check your server version and its packaged resources.")
            return response.structured_content

        delta = await call("bambu_compare_projects", source=before, target=after)
        check(delta["geometry_unchanged"] and not delta["changes_truncated"], "Unexpected geometry or truncation")
        check(delta["change_count"] == 1, "Expected one saved setting change")
        row = delta["changes"][0]
        check([row[k] for k in ("scope", "key", "before", "after")] == ["global", "wall_loops", "2", "4"],
              "Unexpected project change")
        results.update(global_wall_loops=[2, 4], geometry_unchanged=True)
        info = await call("bambu_inspect_project", path=after, keys=["print_settings_id", "layer_height"])
        height = info["layer_height_comparison"]
        check(height["differs_from_name"] and height["saved_mm"] == 0.16 and
              height["nominal_mm_from_name"] == 0.20, "Preset label was confused with the saved setting")
        check(not info["contains_sliced_toolpath"], "Unexpected toolpath")
        results.update(label_mm=height["nominal_mm_from_name"], saved_mm=height["saved_mm"])
        layout = await call("bambu_project_structure", path=after)
        check(layout["plate_count"] == 1 and layout["object_count"] == 2, "Incorrect demo layout")
        plate = layout["plates"][0]
        check({str(i["object_id"]) for i in plate["instances"]} == {"1", "2"}, "Unexpected objects")
        for label, number, scope, expected in [("A", "1", "global", [2, 4]), ("B", "2", "object", [3, 3])]:
            values = []
            for path in (before, after):
                record = await call("bambu_effective_settings", path=path, plate_id=plate["plate_id"],
                                    object_id=number, keys=["wall_loops"])
                check(not record["unresolved_scopes"], f"Unexpected scope on object {label}")
                check(record["origins"]["wall_loops"]["scope"] == scope, f"Wrong source for {label}")
                check(record.get("final_slice_effective_values_verified") is False, "Toolpath not supplied")
                values.append(int(record["settings"]["wall_loops"]))
            check(values == expected, f"Wall counts on {label} did not match")
            results["objects"][label] = {"scope": scope, "wall_loops": values}
    verify_fixtures()
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    asyncio.run(run())
