from mcp.server.mcpserver import MCPServer

from tools.calendar import (
    create_event,
    edit_event,
    get_events,
    remove_event,
    reschedule_event,
)
from tools.tasks import (
    create_task,
    get_tasks,
    mark_task_done,
    remove_task,
)
from tools.vault import (
    check_links,
    create_note,
    edit_note,
    find_notes,
    get_note,
    list_all_notes,
    remove_note,
)

mcp = MCPServer("personal-assistant")
# tasks
mcp.tool()(create_task)
mcp.tool()(get_tasks)
mcp.tool()(mark_task_done)
mcp.tool()(remove_task)  # asks the user via elicitation before deleting
# calendar
mcp.tool()(create_event)
mcp.tool()(get_events)
mcp.tool()(edit_event)
mcp.tool()(remove_event)  # asks the user via elicitation before deleting
mcp.tool()(reschedule_event)  # asks the user via elicitation before moving
# vault
mcp.tool()(create_note)
mcp.tool()(get_note)
mcp.tool()(edit_note)
mcp.tool()(remove_note)
mcp.tool()(find_notes)
mcp.tool()(list_all_notes)
mcp.tool()(check_links)

if __name__ == "__main__":
    mcp.run()
