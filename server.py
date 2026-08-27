from mcp.server.mcpserver import MCPServer

from tools.tasks import create_task, get_tasks, mark_task_done
from tools.calendar import create_event, get_events, edit_event, remove_event


mcp = MCPServer("personal-assistant")
# tasks
mcp.tool()(create_task)
mcp.tool()(get_tasks)
mcp.tool()(mark_task_done)
# calendar
mcp.tool()(create_event)
mcp.tool()(get_events)
mcp.tool()(edit_event)
mcp.tool()(remove_event)

if __name__ == "__main__":
    mcp.run()
