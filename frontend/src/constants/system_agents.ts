/**
 * Stable IDs for platform system agents. Mirror of the constants in
 * `backend/app/system_tools/builder_tool_seeds.py`. Same UUIDs in every env.
 *
 * If you change a value here, change it in `builder_tool_seeds.py` too and
 * ship a fresh Alembic migration.
 */

export const SYSTEM_APP_BUILDER_AGENT_ID = "00000000-0000-4000-8000-000000000001"
