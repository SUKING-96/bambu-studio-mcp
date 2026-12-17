"""Real child-process MCP handshake. Never activates or writes to an application."""
import asyncio
import json
import os
import queue
import threading
from pathlib import Path
import sys
import subprocess
import pytest

from mcp import Client
from mcp.client.stdio import StdioServerParameters


@pytest.mark.parametrize("mode", ["auto", "legacy"])
def test_stdio_knowledge_and_read_only_action_rejection(mode):
    async def run():
        root = Path(__file__).resolve().parents[1]
        params = StdioServerParameters(command=sys.executable,
            args=["-m", "bambu_mcp.server", "--mode", "read-only"],
            cwd=str(root), env={**os.environ, "PYTHONIOENCODING": "utf-8"})
        # A cold import from this workstation's project drive can exceed 20 s.
        # The separate EOF test below measures shutdown after a real handshake.
        async with Client(params, read_timeout_seconds=90, mode=mode) as client:
            tools = (await client.list_tools()).tools
            names = {t.name for t in tools}
            assert {"bambu_status", "bambu_windows", "bambu_observe", "bambu_act",
                    "bambu_search_parameters", "bambu_parameter_details", "bambu_search_notes", "bambu_read_note",
                    "bambu_commands", "bambu_command", "bambu_crop", "bambu_wait_for_text",
                    "bambu_inspect_project", "bambu_create_project_variant", "bambu_scan_controls",
                    "bambu_ui_coverage", "bambu_list_profiles", "bambu_profile_details", "bambu_parameter_catalog",
                    "bambu_locate_parameter", "bambu_knowledge_overview", "bambu_research_records", "bambu_inspect_slice",
                    "bambu_settings_pages", "bambu_parameter_routes", "bambu_project_structure",
                    "bambu_effective_settings", "bambu_validate_updates", "bambu_compare_projects",
                    "bambu_review_workflow", "bambu_record_print_result", "bambu_print_results",
                    "bambu_parameter_conditions", "bambu_compare_view", "bambu_select_menu_item", "bambu_cli_info"} <= names
            status = await client.call_tool("bambu_status", {})
            assert not status.is_error
            assert status.structured_content["mode"] == "read-only"
            assert status.structured_content["implementation_revision"] == "2026-12-13-studio-native-r2"
            assert {"bambu_inspect_paint", "bambu_paint_faces", "bambu_native_slice"} <= names
            assert {"bambu_run_studio_lab", "bambu_plan_infill", "bambu_create_infill_variant"} <= names
            assert {"bambu_saved_machine_context", "bambu_compare_toolpaths", "bambu_local_job_status"} <= names
            missing = await client.call_tool("bambu_local_job_status", {"job_id":"Z"*32})
            assert missing.is_error and "unknown" in str(missing.content)
            assert set(status.structured_content["private_lab_scenarios"]) == {"support","paint","clone","variable_height"}
            closed = await client.call_tool("bambu_run_studio_lab", {"scenario":"paint", "run_name":"deny_read_only"})
            assert closed.is_error and "read-only" in str(closed.content)
            conditions = await client.call_tool("bambu_parameter_conditions", {
                "keys": ["support_threshold_angle", "ironing_speed", "layer_height"],
                "settings": {"enable_support": True, "support_type": "normal(manual)", "ironing_type": "top"},
                "app_version": "02.08.04.57"})
            assert not conditions.is_error
            condition_data = conditions.structured_content
            assert condition_data["ui_verified"] is False
            assert condition_data["parameters"][0]["predicted_enabled"] is False
            assert condition_data["parameters"][1]["predicted_visible"] is True
            assert condition_data["parameters"][2]["reason"] == "rule_not_covered"
            conditions_bad = await client.call_tool("bambu_parameter_conditions", {"keys": [], "settings": {}})
            assert conditions_bad.is_error
            coverage = await client.call_tool("bambu_ui_coverage", {})
            assert not coverage.is_error
            assert coverage.structured_content["target"] == "whole_Bambu_Studio_including_unopened_and_conditional_views"
            overview = await client.call_tool("bambu_knowledge_overview", {})
            assert not overview.is_error
            assert overview.structured_content["note_count"] > 8
            records = await client.call_tool("bambu_research_records", {"kind":"material", "query":"TPU 85A", "limit":5})
            assert not records.is_error
            assert records.structured_content["records"][0]["canonical_base_name"] == "Bambu TPU 85A"
            assert records.structured_content["current_hardware_verified"] is False
            commands = await client.call_tool("bambu_commands", {})
            assert commands.structured_content["commands"]["save_project_as_dialog"]["shortcut"] == "Ctrl+Shift+S"
            commands_29 = await client.call_tool("bambu_commands", {"app_version": "02.09.02.65"})
            assert not commands_29.is_error
            mapped = commands_29.structured_content["commands"]
            assert len(mapped) == 33 and mapped["tool_fuzzy_skin"]["shortcut"] == "H"
            assert mapped["show_wireframe"]["requires_canvas_focus"] is True
            assert "GLCanvas3D.cpp#L5228" in mapped["show_wireframe"]["source"]
            unsupported_commands = await client.call_tool("bambu_commands", {"app_version": "02.09.02.66"})
            assert unsupported_commands.is_error
            search = await client.call_tool("bambu_search_parameters", {"query": "layer_height"})
            assert not search.is_error
            assert search.structured_content["matches"][0]["key"] == "layer_height"
            routes = await client.call_tool("bambu_parameter_routes", {"key":"layer_height"})
            assert not routes.is_error
            assert "object" in routes.structured_content["scopes"]
            pages = await client.call_tool("bambu_settings_pages", {"section":"filament"})
            assert not pages.is_error
            assert pages.structured_content["pages"]
            blocked = await client.call_tool("bambu_act", {"observation_id": "no-observation", "action": "click", "element_id": "0"})
            assert blocked.is_error
            assert "read-only" in str(blocked.content)
            command_blocked = await client.call_tool("bambu_command", {"observation_id": "none", "command": "import_model_dialog"})
            assert command_blocked.is_error
            assert "read-only" in str(command_blocked.content)
            menu_blocked = await client.call_tool("bambu_select_menu_item", {"observation_id": "none", "menu_path": ["test"]})
            assert menu_blocked.is_error and "read-only" in str(menu_blocked.content)
            write_blocked = await client.call_tool("bambu_create_project_variant", {"path": "absent.3mf", "name": "never.3mf", "updates": {"layer_height": "0.12"}})
            assert write_blocked.is_error
            assert "read-only" in str(write_blocked.content)
            feedback_blocked = await client.call_tool("bambu_record_print_result", {
                "project":"absent.3mf", "sliced":"absent.3mf", "outcome":"failed",
                "context":{}, "observations":"not a real trial"})
            assert feedback_blocked.is_error and "read-only" in str(feedback_blocked.content)
            invalid = await client.call_tool("bambu_read_note", {"name": "../../secret"})
            assert invalid.is_error
    asyncio.run(run())


def test_stdio_server_accepts_immediate_eof_during_cold_start():
    result = subprocess.run([sys.executable, "-m", "bambu_mcp.server"],
                            input="", capture_output=True, text=True, timeout=90)
    assert result.returncode == 0
    assert result.stdout == ""


def test_stdio_server_exits_when_client_closes_stdin():
    """Give cold startup its own bound and retain a 10-second exit deadline."""
    command = [sys.executable, "-X", "utf8", "-m", "bambu_mcp.server", "--mode", "read-only"]
    with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, text=True, encoding="utf8") as child:
        replies = queue.Queue()
        reader = threading.Thread(target=lambda: replies.put(child.stdout.readline()), daemon=True)
        try:
            reader.start()
            request = {"jsonrpc": "2.0", "id": 1, "method": "initialize",
                       "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                                  "clientInfo": {"name": "stdio-exit-test", "version": "1"}}}
            child.stdin.write(json.dumps(request) + "\n")
            child.stdin.flush()
            response = json.loads(replies.get(timeout=90))
            assert response["id"] == 1 and response["result"]["serverInfo"]["name"] == "bambu-studio-local"
            child.stdin.write('{"jsonrpc":"2.0","method":"notifications/initialized"}\n')
            child.stdin.close()
            assert child.wait(timeout=10) == 0
            assert not child.stdout.read()
        finally:
            if child.poll() is None:
                child.kill()
                child.wait(timeout=5)
            reader.join(timeout=3)
