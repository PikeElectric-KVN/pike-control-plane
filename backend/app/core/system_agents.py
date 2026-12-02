"""Stable IDs and scoping policy for platform-wide system agents.

Deliberately dependency-free. `app/system_tools/__init__.py` eagerly imports
`builder_handlers`, which imports `AgentService` — so anything AgentService
itself depends on must not live under `app.system_tools`, or importing the
service becomes a cycle. `builder_tool_seeds` re-exports
SYSTEM_APP_BUILDER_AGENT_ID from here, so it stays the single source of truth
for the migrations and the generated frontend constant.
"""
from __future__ import annotations

# The App Builder: a single system agent (agents.app_id IS NULL, is_system=true)
# reachable from every app. Committed to source — identical in all environments.
SYSTEM_APP_BUILDER_AGENT_ID = "00000000-0000-4000-8000-000000000001"

# Agents whose chat history is app-level: every member of the app sees the whole
# conversation, attributed by author. The App Builder qualifies because its
# transcript is the team's record of how the app was built — it should not be
# scattered across individual accounts or lost when someone leaves the team.
#
# Keyed on the fixed UUID rather than `is_system` so no other agent's scoping can
# change by accident. Ordinary app agents stay per-user: a support or HR agent
# chat is personal to whoever asked.
SHARED_HISTORY_AGENT_IDS = {SYSTEM_APP_BUILDER_AGENT_ID}
