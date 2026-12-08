"""Part 3: the voice client's options leave the model nothing but the pass-through.

Free: builds the options without starting Claude Code.
"""

import anyio
import pytest
from mcp.client.stdio import StdioServerParameters

import voice.test_client
from voice.passthrough import SERVER_NAME
from voice.test_client import CONFIRM_TIMEOUT_S, TOOL_TIMEOUT_MS, build_options

pytestmark = pytest.mark.anyio

DUMMY = {"type": "sdk", "name": SERVER_NAME, "instance": object()}


def test_options_locked_down():
    options = build_options(DUMMY)
    assert options.tools == []
    assert options.allowed_tools == [f"mcp__{SERVER_NAME}__*"]
    assert {
        "Bash",
        "Write",
        "Edit",
        "MultiEdit",
        "NotebookEdit",
        "Read",
        "LS",
        "Glob",
        "Grep",
        "WebFetch",
        "WebSearch",
        "Task",
        "Agent",
        "Skill",
        "TodoWrite",
        "ToolSearch",
        "BashOutput",
        "KillShell",
    } <= set(options.disallowed_tools)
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


async def test_unreachable_server_is_one_readable_line(monkeypatch):
    monkeypatch.setattr(
        voice.test_client,
        "server_params",
        lambda: StdioServerParameters(command="false"),
    )
    with anyio.fail_after(10):
        with pytest.raises(SystemExit) as exit_info:
            await voice.test_client.main("hello")
    message = str(exit_info.value)
    assert message.startswith("Couldn't start the personal-assistant server")
    assert "\n" not in message


def test_server_starts_with_this_python_not_uv_run():
    """`uv run` can resolve or install packages first, which a first run could
    spend inside the service's 60 s start-up limit. The voice client already
    runs in the project's environment, so start server.py with the same Python."""
    import sys

    params = voice.test_client.server_params()
    assert params.command == sys.executable
    assert params.args == [str(voice.test_client.REPO_ROOT / "server.py")]
    assert str(params.cwd) == str(voice.test_client.REPO_ROOT)
