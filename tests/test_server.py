from __future__ import annotations

import asyncio

from esxi_fleet_mcp.server import mcp


def test_expected_tools_are_registered():
    tools = asyncio.run(mcp.get_tools())
    expected = {
        "list_hosts", "fleet_overview", "fleet_vms", "fleet_datastores",
        "fleet_snapshots", "fleet_events", "fleet_health", "host_detail", "vm_detail",
    }
    assert expected <= set(tools)


def test_every_tool_has_description():
    tools = asyncio.run(mcp.get_tools())
    missing = [name for name, tool in tools.items() if not (tool.description or "").strip()]
    assert missing == []
