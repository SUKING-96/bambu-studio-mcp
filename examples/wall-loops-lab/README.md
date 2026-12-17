# Why did only one part get more walls?

[简体中文](README.zh-CN.md) · [Before](before.3mf) · [After](after.3mf)

Two copies of a block sit on one plate. You change the global number of wall loops from **2 to 4**. What should you see when you inspect the two objects?

| Saved field | Before | After | Where it comes from |
| --- | ---: | ---: | --- |
| Global wall loops | 2 | 4 | Project settings |
| Block A · object 1 | 2 | 4 | Inherited from the project |
| Block B · object 2 | 3 | 3 | Local override on object 2 |
| Layer height | 0.16 mm | 0.16 mm | Saved field, despite “0.20mm Demo” in the preset name |

Only the global setting changed. The two model entries are identical between files. Once you know B has its own value, you can decide whether to retain that exception or clear it in a **copy** and inspect the resulting paths.

## Try the read-only example

Open this folder in a client with the Bambu Studio MCP enabled in `read-only` mode. Send this request to your assistant.

> Compare before.3mf and after.3mf in this folder without making changes. Identify the objects and their plate. Report the saved wall loop count and its source for each object in both projects. Check whether the preset label matches the saved layer height. Did the model data change? Which claims would require an actual slice?

To reproduce the check in a terminal, use the Python environment that has the server installed and run these commands from this directory.

```sh
python make_demo.py --check
python check_demo.py
```

The first command needs only Python's standard library. With the server installed, the second launches a local read-only stdio session, uses four file inspection tools and verifies the table above. It also confirms that both files stay byte-for-byte unchanged. No printer or active Studio window is required for this example.

## Files and scope

- [make_demo.py](make_demo.py) creates both fixtures from scratch. To regenerate them elsewhere, use `python make_demo.py --output fresh-samples`. Existing files with different contents are preserved.
- [check_demo.py](check_demo.py) calls `bambu_compare_projects`, `bambu_inspect_project`, `bambu_project_structure` and `bambu_effective_settings`.
- The two small synthetic 3MF fixtures each contain two 20 × 16 × 6 mm meshes plus a minimal set of example settings. They omit printer and filament profiles, toolpaths, account data, thumbnails and machine commands. They are parser fixtures for reading saved settings. Do not send them to a printer.

**What remains unknown** — The number of walls a slicer can fit into a narrow region depends on the actual geometry and slicing configuration. Check a real slice before deciding what the toolpath will do. Part strength requires a suitable physical test.
