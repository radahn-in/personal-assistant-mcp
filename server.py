from mcp.server.mcpserver import MCPServer

from tools.calendar import (
    confirm_delete_event,
    confirm_reschedule_event,
    create_event,
    edit_event,
    get_events,
    remove_event,
)
from tools.tasks import (
    confirm_delete_task,
    create_task,
    get_tasks,
    mark_task_done,
    remove_task,
)

mcp = MCPServer("personal-assistant")
# tasks
mcp.tool()(create_task)
mcp.tool()(get_tasks)
mcp.tool()(mark_task_done)
mcp.tool()(remove_task)
mcp.tool()(confirm_delete_task)
# calendar
mcp.tool()(create_event)
mcp.tool()(get_events)
mcp.tool()(edit_event)
mcp.tool()(remove_event)
mcp.tool()(confirm_delete_event)
mcp.tool()(confirm_reschedule_event)
if __name__ == "__main__":
    mcp.run()
