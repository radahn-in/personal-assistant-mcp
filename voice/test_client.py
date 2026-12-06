import anyio
from claude_agent_sdk import ClaudeSDKClient, ClaudeAgentOptions


async def main():
    options = ClaudeAgentOptions(cwd="/home/radahn-in/projects/personal-assistant-mcp/")

    async with ClaudeSDKClient(options=options) as client:
        await client.query("What tasks do i have pending")
        async for message in client.receive_response():
            print(message)


anyio.run(main)
