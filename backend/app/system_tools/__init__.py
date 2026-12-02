"""System tools — built-in tools that wrap platform service calls.

System tools are stored in the database as ordinary `tools` rows (with
`is_system=true, app_id=null`), but their execution bypasses the sandboxed
[`run_tool_code`](app/services/tool_service.py) used for user-defined tools.
Instead, [`agent_loop_service`](app/services/agent_loop_service.py) dispatches
to a Python handler registered here via [`@register`](app.system_tools.registry).

Importing this package registers all handlers as a side-effect.
"""
from app.system_tools import registry  # noqa: F401  — registers dispatch()
from app.system_tools import builder_handlers  # noqa: F401  — registers App Builder handlers
from app.system_tools import kb_handlers  # noqa: F401  — registers the KB tools (list + search)
