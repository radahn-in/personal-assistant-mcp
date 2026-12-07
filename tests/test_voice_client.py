"""Part 3: the voice client's options leave the model nothing but the pass-through.

Free: builds the options without starting Claude Code.
"""

import anyio
import pytest
from mcp.client.stdio import StdioServerParameters

from tests.helpers import ScriptedConfirmer
from voice.passthrough import SERVER_NAME, open_upstream
from voice.test_client import CONFIRM_TIMEOUT_S, TOOL_TIMEOUT_MS, build_options

pytestmark = pytest.mark.anyio

DUMMY = {"type": "sdk", "name": SERVER_NAME, "instance": object()}


def test_options_locked_down():
    options = build_options(DUMMY)
    assert options.tools == []
    assert options.allowed_tools == [f"mcp__{SERVER_NAME}__*"]
    assert {"Bash", "Write", "Edit"} <= set(options.disallowed_tools)
    assert options.setting_sources == []
    assert options.strict_mcp_config is True
    assert list(options.mcp_servers) == [SERVER_NAME]
    assert options.mcp_servers[SERVER_NAME] is DUMMY
    assert TOOL_TIMEOUT_MS == 180_000 and CONFIRM_TIMEOUT_S == 60.0
    assert int(options.env["MCP_TOOL_TIMEOUT"]) == TOOL_TIMEOUT_MS
    assert TOOL_TIMEOUT_MS > CONFIRM_TIMEOUT_S * 1000


def test_tool_timeout_can_be_overridden():
    options = build_options(DUMMY, tool_timeout_ms=5000)
    assert options.env["MCP_TOOL_TIMEOUT"] == "5000"


async def test_build_passthrough_fails_fast_when_server_unreachable():
    with anyio.fail_after(10):
        with pytest.raises(Exception):  # noqa: B017 - any failure, as long as it's fast
            async with open_upstream(
                StdioServerParameters(command="false"), ScriptedConfirmer()
            ):
                pass
