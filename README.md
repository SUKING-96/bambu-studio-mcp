# Bambu Studio MCP

[简体中文](README.zh-CN.md) · [Read-only demo](examples/wall-loops-lab/README.md) · [FDM Printing Skill](https://github.com/SUKING-96/fdm-printing-skill)

An unofficial local [Model Context Protocol](https://modelcontextprotocol.io/) server for inspecting Bambu Studio projects on Windows. Ask an AI assistant where a setting came from, what changed between project revisions and what the exported toolpaths actually contain.

## Why does only one part respond?

Two blocks sit on one plate. You change the global wall count from 2 to 4. The second block still reports 3.

| Saved value | Before | After | Source |
| --- | ---: | ---: | --- |
| Block A | 2 | **4** | Global setting |
| Block B | 3 | **3** | Object override |

[Try the two example files](examples/wall-loops-lab/README.md). They contain synthetic geometry and a small set of saved fields. You can reproduce this result without opening Studio or connecting a printer.

## Quick start

Use Windows and Python 3.13. Download or clone this repository, open PowerShell in the repository root and run the following commands.

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install .
.\.venv\Scripts\python.exe examples\wall-loops-lab\check_demo.py
```

The demo starts the installed server over stdio and checks the example values. The client and server run on the same machine. Use the client's normal MCP settings to add a command that points to the installed executable. Replace the example path with your own. Use one command argument per array entry.

```json
{
  "mcpServers": {
    "bambu": {
      "command": "C:/work/bambu-studio-mcp/.venv/Scripts/bambu-studio-mcp.exe",
      "args": ["--mode", "read-only"]
    }
  }
}
```

For Codex, use this equivalent TOML entry in the intended configuration scope.

```toml
[mcp_servers.bambu]
command = 'C:\work\bambu-studio-mcp\.venv\Scripts\bambu-studio-mcp.exe'
args = ["--mode", "read-only"]
```

Start a fresh client session. Ask for `bambu_status` and verify the mode. For a nonstandard Studio installation, supply the full executable path with `--exe`. For the stand-alone file demo the executable is unnecessary.

## Ask a useful question

| Question | Tools |
| --- | --- |
| Does the layer height match the preset name? | `bambu_inspect_project` |
| Did an object or part override the global walls? | `bambu_project_structure`, `bambu_effective_settings` |
| Did I change a setting, the mesh, or both? | `bambu_compare_projects` |
| Which setting affects whether a field is editable? | `bambu_parameter_routes`, `bambu_parameter_conditions` |
| Did the exported toolpath change? | `bambu_inspect_slice`, `bambu_compare_toolpaths` |

Give absolute paths to local files. A saved project cannot tell you about unsaved edits in the running application. A setting alone cannot establish the final toolpath, machine state or physical quality.

## Choose a mode deliberately

| Mode | Scope |
| --- | --- |
| `read-only` (default) | Inspect files, offline references and supported local window state. No interactive UI input, project writes or launching Studio through the server. |
| `workspace` | Also allows new local outputs and supported native jobs. Use copies and an isolated output directory. |
| `interactive` | Also allows foreground UI actions. Clicks or keystrokes can trigger real machine actions. Use only under direct supervision. |

Keep the default for inspection. Read-only tools may return local paths, project data and requested screenshots to the MCP client. Check the privacy policy of your AI client before giving it access to private designs. Do not publish your original 3MF files, machine commands or account and device details in an issue.

## Scope and testing

- This is a release candidate. The historical parameter index references Bambu Studio `02.08.04.57`. Native slicing is gated to `02.09.02.65`. Specify the correct version for versioned metadata. Unknown entries remain unresolved.
- The Windows UI and native operations need your own compatible Studio installation. Use a disposable copy and review the actual output. File checks do not certify calibration, strength or print safety.
- For local tests, install the pinned test dependencies from `requirements-lock.txt` in a separate environment, install the project, then run `python -m pytest -q`. Tests requiring private development captures and optional OS capabilities may skip.
- [Open a reproducible issue](https://github.com/SUKING-96/bambu-studio-mcp/issues) with the minimum sanitized example and the behavior you expected.

## License and attribution

[AGPL-3.0-only](LICENSE) · [Third-party references](NOTICE.md) · [Upstream Bambu Studio](https://github.com/bambulab/BambuStudio). This community project is independent of Bambu Lab.

[Sample Codex configuration](codex-config.example.toml)
