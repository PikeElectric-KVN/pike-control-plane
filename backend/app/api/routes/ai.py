from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import (
    get_current_user,
    get_db,
    require_app_config_access,
    require_app_member,
)
from app.core.errors import ForbiddenError, PikeException
from app.llm import FAST, SMART, builder_model, resolve_llm, response_text
from app.models.ai_build_log import AIBuildLog
from app.models.ai_chat_history import AIChatHistory
from app.models.app_membership import AppMembership
from app.models.user import User
from app.services.ai_service import AIQueryService
from app.services.ai_chat_service import AIChatService
from app.services.permission_service import PermissionService

router = APIRouter()


class AIQueryRequest(BaseModel):
    question: str


class AIQueryResponse(BaseModel):
    sql: str
    columns: list[str]
    rows: list[dict]
    row_count: int
    error: str | None = None


class AttachmentItem(BaseModel):
    name: str
    type: str   # MIME type
    data: str   # base64-encoded content (no data: prefix)


class AIBuildLogEntry(BaseModel):
    """Legacy AI Builder history entry — kept for back-compat with the
    GET /apps/{id}/ai/build-history endpoint while existing AIBuildLog rows
    are still referenced. Going forward, conversations live in
    `agent_chat_messages` against the App Builder system agent.
    """
    id: str
    prompt: str
    summary: dict[str, Any] | None
    plan: dict[str, Any] | None
    created_at: datetime

    model_config = {"from_attributes": True}


async def _require_ai_run(db: AsyncSession, user_id: str, app_id: str) -> None:
    """The gate every model-backed route in this file needs.

    App membership alone is not it: a Viewer is a member, and the built-in
    Viewer role deliberately carries no `ai` grant precisely because an AI turn
    costs money. The three designer helpers — generate-formula,
    generate-validation-sql, validation-sql-chat — went straight from
    `require_app_member` to `resolve_llm` and so were callable in a loop by a
    read-only role.
    """
    if not await PermissionService(db).check_permission(user_id, app_id, "ai", "run"):
        raise ForbiddenError("You do not have 'run' permission on 'ai'")


@router.post("/apps/{app_id}/ai/query", response_model=AIQueryResponse, tags=["ai"])
async def ai_query(
    app_id: str,
    data: AIQueryRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _: Annotated[AppMembership, Depends(require_app_member)],
) -> AIQueryResponse:
    """Convert a natural language question into SQL and return results."""
    if not await PermissionService(db).check_permission(current_user.id, app_id, "ai", "run"):
        raise ForbiddenError("You do not have 'run' permission on 'ai'")
    service = AIQueryService(db)
    result = await service.generate_sql(app_id=app_id, question=data.question, actor_id=current_user.id)
    return AIQueryResponse(**result)


# NOTE: POST /apps/{app_id}/ai/build was removed. The App Builder system agent
# (POST /apps/{app_id}/agents/{SYSTEM_APP_BUILDER_AGENT_ID}/invoke) replaces it.


# ── AI Chat ──────────────────────────────────────────────────────────────────

class AIChatRequest(BaseModel):
    message: str
    attachments: list[AttachmentItem] = []
    # Conversation/session this message belongs to. The chat UI generates a
    # fresh id per new chat; turns are persisted + replayed within it.
    session_id: str | None = None


class AIChatResponse(BaseModel):
    intent: str  # "query" | "write" | "text"
    chat_history_id: str | None = None  # DB id for this turn; used when executing writes
    # query result fields
    sql: str | None = None
    columns: list[str] = []
    rows: list[dict] = []
    row_count: int = 0
    chart_type: str | None = None
    x_key: str | None = None
    y_keys: list[str] = []
    title: str | None = None
    error: str | None = None
    # write preview fields
    action_type: str | None = None
    preview_text: str | None = None
    # plain text reply
    response_text: str | None = None
    # token usage for the live counter
    output_tokens: int | None = None


class AIChatSessionResponse(BaseModel):
    session_id: str | None = None  # None = legacy pre-sessions conversation
    title: str
    message_count: int
    updated_at: datetime


class AIChatSessionsResponse(BaseModel):
    sessions: list[AIChatSessionResponse] = []


class AIExecuteRequest(BaseModel):
    sql: str
    action_type: str
    chat_history_id: str | None = None


class AIExecuteResponse(BaseModel):
    rows_affected: int
    action_type: str
    error: str | None = None


class AIChatHistoryEntry(BaseModel):
    id: str
    user_message: str
    ai_response: dict[str, Any]
    execution_result: dict[str, Any] | None
    created_at: datetime

    model_config = {"from_attributes": True}


@router.post("/apps/{app_id}/ai/chat", response_model=AIChatResponse, tags=["ai"])
async def ai_chat(
    app_id: str,
    data: AIChatRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _: Annotated[AppMembership, Depends(require_app_member)],
) -> AIChatResponse:
    """Process a natural-language chat message: returns query results, write previews, or text."""
    perm = PermissionService(db)
    if not await perm.check_permission(current_user.id, app_id, "ai", "run"):
        raise ForbiddenError("You do not have 'run' permission on 'ai'")

    can_write = await perm.check_permission(current_user.id, app_id, "record", "edit")

    # Fetch recent history for this user (scoped to the current session) so the
    # AI has conversation context within the open conversation only.
    # `ai_chat_history` is Tier B — on the app's shard (migration d002).
    from app.db.routing import data_db_for_app

    chat_data = await data_db_for_app(db, app_id)
    hist_result = await chat_data.execute(
        select(AIChatHistory)
        .where(
            AIChatHistory.app_id == app_id,
            AIChatHistory.user_id == current_user.id,
            AIChatHistory.session_id == data.session_id,
        )
        .order_by(AIChatHistory.created_at.desc())
        .limit(8)
    )
    recent = list(reversed(hist_result.scalars().all()))
    history_dicts = [
        {"user_message": h.user_message, "ai_response": h.ai_response}
        for h in recent
    ]

    service = AIChatService(db)
    attachments = [{"name": a.name, "type": a.type, "data": a.data} for a in data.attachments]
    result = await service.process_message(
        app_id=app_id,
        message=data.message,
        actor_id=current_user.id,
        history=history_dicts,
        attachments=attachments,
    )

    # If the AI generated a write action but the user can't write records, suppress it
    if result.get("action_type") and not can_write:
        result = {
            **result,
            "intent": "text",
            "response_text": "You have view-only access to this app and cannot create, edit, or delete records.",
            "action_type": None,
            "sql": None,
            "preview_text": None,
            "rows": [],
            "error": None,
        }

    # Persist to history (best-effort; never let a history save failure kill the response)
    chat_history_id: str | None = None
    try:
        stored_response = {**result, "rows": result.get("rows", [])[:50]}
        history_entry = AIChatHistory(
            app_id=app_id,
            user_id=current_user.id,
            user_message=data.message,
            ai_response=stored_response,
            session_id=data.session_id,
            input_tokens=result.get("input_tokens"),
            output_tokens=result.get("output_tokens"),
        )
        chat_data.add(history_entry)
        await chat_data.flush()
        await chat_data.refresh(history_entry)
        chat_history_id = history_entry.id
    except Exception:
        pass  # history is non-critical; still return the AI response

    return AIChatResponse(**result, chat_history_id=chat_history_id)


@router.post("/apps/{app_id}/ai/execute", response_model=AIExecuteResponse, tags=["ai"])
async def ai_execute(
    app_id: str,
    data: AIExecuteRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _: Annotated[AppMembership, Depends(require_app_member)],
) -> AIExecuteResponse:
    """Execute a user-confirmed write action (INSERT / UPDATE / DELETE)."""
    perm = PermissionService(db)
    if not await perm.check_permission(current_user.id, app_id, "ai", "run"):
        raise ForbiddenError("You do not have 'run' permission on 'ai'")

    # Enforce record-level permissions for the specific write operation
    action_lower = data.action_type.lower()
    if action_lower == "insert":
        if not await perm.check_permission(current_user.id, app_id, "record", "create"):
            raise ForbiddenError("You do not have permission to create records")
    elif action_lower in ("update", "upsert"):
        if not await perm.check_permission(current_user.id, app_id, "record", "edit"):
            raise ForbiddenError("You do not have permission to edit records")
    elif action_lower == "delete":
        if not await perm.check_permission(current_user.id, app_id, "record", "delete"):
            raise ForbiddenError("You do not have permission to delete records")

    service = AIChatService(db)
    # The checks above are app-wide; per-table permission and row / field
    # restrictions are checked against the tables the SQL actually names.
    result = await service.execute_action(
        app_id=app_id, sql=data.sql, action_type=data.action_type, actor_id=current_user.id,
    )

    # Update the history entry with the execution result (best-effort; never 500 on failure)
    if data.chat_history_id:
        try:
            # `ai_chat_history` is Tier B, so the row lives on the app's shard
            # and the app id is what finds it. The added `app_id` predicate is
            # what scopes the lookup now — an id alone would be a question the
            # wrong shard could answer "not found" to.
            from app.db.routing import data_db_for_app

            chat_data = await data_db_for_app(db, app_id)
            history_result = await chat_data.execute(
                select(AIChatHistory).where(
                    AIChatHistory.id == data.chat_history_id,
                    AIChatHistory.app_id == app_id,
                    AIChatHistory.user_id == current_user.id,
                )
            )
            entry = history_result.scalar_one_or_none()
            if entry:
                entry.execution_result = result
                await chat_data.flush()
        except Exception:
            pass  # history update is non-critical; don't fail the action

    return AIExecuteResponse(**result)


@router.get("/apps/{app_id}/ai/chat-history", response_model=list[AIChatHistoryEntry], tags=["ai"])
async def ai_chat_history(
    app_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _: Annotated[AppMembership, Depends(require_app_member)],
    session_id: str | None = None,
) -> list[AIChatHistoryEntry]:
    """Return this user's chat history for one session, newest first. A fresh
    `session_id` (no turns yet) returns an empty list."""
    rows = await AIChatService(db).list_history(app_id, current_user.id, session_id=session_id)
    # list_history is chronological; the UI's historyToMessages reverses
    # newest-first, so return newest-first to match the prior contract.
    entries = list(reversed(rows))
    return [AIChatHistoryEntry.model_validate(e) for e in entries]


@router.get("/apps/{app_id}/ai/chat-sessions", response_model=AIChatSessionsResponse, tags=["ai"])
async def ai_chat_sessions(
    app_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _: Annotated[AppMembership, Depends(require_app_member)],
) -> AIChatSessionsResponse:
    """List this user's past AI Chat conversations (sessions), newest first."""
    sessions = await AIChatService(db).list_sessions(app_id, current_user.id)
    return AIChatSessionsResponse(
        sessions=[AIChatSessionResponse(**s) for s in sessions],
    )


@router.delete("/apps/{app_id}/ai/chat-history", status_code=204, tags=["ai"])
async def clear_ai_chat_history(
    app_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _: Annotated[AppMembership, Depends(require_app_member)],
    session_id: str | None = None,
) -> None:
    """Delete this user's AI Chat history for one session."""
    await AIChatService(db).flush_history(app_id, current_user.id, session_id=session_id)


# ── Python code generation ────────────────────────────────────────────────────

class ChatTurn(BaseModel):
    """One turn in the Debug-modal Python AI chat. `code` is only set on
    assistant turns; the frontend shows the explanation and applies the code
    to the editor."""
    role: str  # "user" | "assistant"
    content: str  # for assistant turns: the prose explanation only
    code: str | None = None


class GeneratePythonRequest(BaseModel):
    prompt: str
    trigger_type: str | None = None
    table_fields: list[str] = []
    existing_code: str | None = None
    # Prior turns in the Debug-modal chat (oldest first). Empty list means
    # this is the first turn — same as the legacy single-shot behavior.
    history: list[ChatTurn] = []


class GeneratePythonResponse(BaseModel):
    code: str
    # Short prose explanation of what the assistant did. Shown in the Debug
    # modal's chat thread; never inserted into the code editor.
    explanation: str = ""


@router.post("/apps/{app_id}/ai/generate-python-code", response_model=GeneratePythonResponse, tags=["ai"])
async def generate_python_code(
    app_id: str,
    data: GeneratePythonRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _: Annotated[AppMembership, Depends(require_app_member)],
) -> GeneratePythonResponse:
    """Generate Python workflow step code from a natural-language prompt."""
    if not await PermissionService(db).check_permission(current_user.id, app_id, "workflow", "edit"):
        raise ForbiddenError("You do not have permission to edit workflows in this app")

    llm = await resolve_llm(db, app_id)

    field_ctx = ""
    if data.table_fields:
        field_ctx = f"\nThe record has these fields: {', '.join(data.table_fields)}."

    trigger_ctx = ""
    if data.trigger_type:
        trigger_ctx = f"\nThis workflow is triggered by: {data.trigger_type.replace('_', ' ')}."

    system = (
        "You are a Python code generator for a workflow automation platform called Pike.\n"
        "Generate a Python code snippet for a single workflow step.\n\n"
        "AVAILABLE VARIABLES (pre-injected — do not import or declare them):\n"
        "  record      – dict of the triggering record's fields, e.g. record['email'], record['amount'].\n"
        "                This is the same data that the platform exposes as `{{trigger.field}}` in non-code\n"
        "                fields (email recipients, webhook payloads, etc.) — in Python use record['field'].\n"
        "  context     – mutable dict shared across ALL steps in this run. Read values written by prior\n"
        "                steps, write values for later steps. The platform's `{{context.key}}` template\n"
        "                tokens map directly to context['key'].\n"
        "  query_table – function: query records from any table in this app.\n"
        "                Signature: query_table(table, filter_col=None, filter_val=None,\n"
        "                                       limit=100, offset=0, sort_col=None, sort_dir='asc')\n"
        "                `table` is the table name (case-insensitive) or its UUID.\n"
        "                Returns a list of record dicts. Use this to look up related rows.\n"
        "                Example: poles = query_table('poles', filter_col='status', filter_val='active')\n"
        "  get_record  – function: fetch one record by id, returns dict or None.\n"
        "                Signature: get_record(table, record_id)\n"
        "                Example: parent = get_record('jobs', record['job_id'])\n"
        "  FPDF        – fpdf2 FPDF class for PDF generation\n"
        "  base64      – standard library base64 module\n"
        "  re          – standard library re module\n"
        "  json        – standard library json module\n"
        "  datetime    – standard library datetime module\n"
        "  time        – standard library time module\n"
        "  math        – standard library math module\n"
        "  random      – standard library random module\n"
        "  string      – standard library string module\n"
        "  collections – standard library collections module\n"
        "  dataclasses – standard library dataclasses module (@dataclass, field,\n"
        "                fields, asdict, astuple)\n"
        "  io          – standard library io module (StringIO, BytesIO for in-memory\n"
        "                file-like objects — preferred over open() when no real file\n"
        "                is needed).\n"
        "  itertools   – standard library itertools module\n"
        "  functools   – standard library functools module\n"
        "  zlib        – standard library zlib module (compression)\n"
        "  struct      – standard library struct module (binary packing/unpacking)\n"
        "  cv2         – OpenCV (headless) for image processing — imread, imwrite,\n"
        "                imdecode, imencode, resize, cvtColor, threshold, etc.\n"
        "  numpy / np  – NumPy for array operations (pre-bound as both 'numpy' and 'np').\n"
        "                Required to build/inspect the buffers cv2 returns.\n\n"
        "Any other module installed in the backend's environment is also importable\n"
        "via `import <module>` — there is no allowlist.\n\n"
        "ENGINE-PROVIDED CONTEXT KEYS (always present, prefixed with _ — read-only):\n"
        "  context['_app_id']         – current app UUID\n"
        "  context['_workflow_id']    – current workflow UUID\n"
        "  context['_workflow_name']  – current workflow name\n"
        "  context['_run_id']         – this run's UUID\n"
        "  context['_trigger_type']   – e.g. 'record_created', 'manual', 'scheduled', 'webhook', 'test'\n"
        "  context['_table_id']       – source table UUID (if any)\n"
        "  context['_record_id']      – triggering record UUID (if any)\n"
        "  context['_current_step_id'] – this step's UUID\n\n"
        "CONTEXT KEYS SET BY PRIOR STEPS (may be present, depending on which actions ran earlier):\n"
        "  context['webhook_response']            – parsed JSON (or text) from a preceding webhook step\n"
        "  context['rest_status_code']            – HTTP status from a preceding REST API step\n"
        "  context['<response_key>']              – REST API response body under the key configured on that step\n"
        "  context['created_record_id']           – UUID inserted by a preceding create_record step\n"
        "  context['approval_status']             – 'approved' or 'rejected' after an approval step resumes\n"
        "  context['approval_note']               – optional note left by the approver\n"
        "  context['<agent_result_key>']          – AI agent output (text or parsed JSON) under the step's configured key\n"
        "  context['agent_input_tokens']          – token counts from the last agent step\n"
        "  context['agent_output_tokens']\n"
        "  context['sharepoint_uploaded_item_id'] – set by a preceding SharePoint upload step\n"
        "  context['sharepoint_created_item_id']  – set by a preceding SharePoint create-list-item step\n"
        "  context['sharepoint_list_items']       – list of items read by a SharePoint read step\n"
        "  context['sharepoint_file_content_base64'] – file contents from a SharePoint download step\n"
        "  context['attachments']                 – accumulating list of files for a following Send Email step\n"
        "  context['<item_var>']                  – inside a Loop body, the current item (item_var per loop config)\n\n"
        "OUTPUT:\n"
        "  - Write results to context so later steps can use them, e.g. context['total'] = 42\n"
        "  - Use print() freely — output is captured and shown in the step's log in Workflow Runs\n"
        "  - To attach a PDF to a following Send Email step:\n"
        "      pdf = FPDF(); ... ; pdf_bytes = pdf.output()\n"
        "      context.setdefault('attachments', []).append({'content': base64.b64encode(pdf_bytes).decode(), 'filename': 'report.pdf'})\n\n"
        "RESPONSE FORMAT:\n"
        "- Write a brief plain-text explanation (1-3 sentences) describing what your code does or what you changed.\n"
        "- Then output the complete Python code inside a ```python fenced block.\n"
        "- The explanation is shown in a chat panel; the code is auto-inserted into the user's editor.\n"
        "- Do not include the explanation inside the code block. Do not output anything after the closing fence.\n\n"
        "FILE I/O:\n"
        "- open(path, mode) is the real builtin — any path the backend process can\n"
        "  reach is fair game. Prefer paths under tempfile.mkdtemp() so successive\n"
        "  runs don't collide and so cleanup is easy.\n"
        "- For pure-memory work (CSV parsing without a real file, JSON streaming,\n"
        "  binary buffers), prefer io.StringIO() / io.BytesIO() over open().\n\n"
        "RULES:\n"
        "- Keep code concise and focused on the task — avoid pulling in heavy\n"
        "  modules or long-running operations unless the task requires them.\n"
        "- There is no `trigger` variable. Use record['field'] — the trigger record's fields are the keys of `record`.\n"
        "- Do not write to keys that start with `_` in context — they're engine-owned.\n"
        "- Raise a plain Exception with a clear message to intentionally fail the step.\n"
        "- Keep code readable."
    )

    existing = (data.existing_code or "").strip()
    if existing:
        # Refine mode — Claude modifies the user's current code instead of
        # writing fresh from a blank slate. Critical for "add a notification"
        # / "fix the date format" / "also write the result to context"
        # kinds of incremental requests; without this every Generate click
        # silently throws away the prior step's code.
        user_msg = (
            f"You are modifying the following existing Python step code:\n\n"
            f"```python\n{existing}\n```\n\n"
            f"Apply this change:{trigger_ctx}{field_ctx}\n\n"
            f"Task: {data.prompt}\n\n"
            f"Return the FULL UPDATED code, not a diff. Preserve any "
            f"working logic that the request didn't ask you to change."
        )
    else:
        user_msg = f"Generate Python code that does the following:{trigger_ctx}{field_ctx}\n\nTask: {data.prompt}"

    # Build the conversation. Prior assistant turns include both the prose
    # explanation and the code they produced — so the model can refer back
    # to earlier code when the user asks for follow-up changes ("now also
    # resize it", "use grayscale instead").
    messages: list[dict] = []
    for turn in data.history:
        if turn.role == "user":
            messages.append({"role": "user", "content": turn.content})
        elif turn.role == "assistant":
            assistant_text = turn.content
            if turn.code:
                assistant_text = (
                    f"{turn.content}\n\n```python\n{turn.code}\n```"
                    if turn.content
                    else f"```python\n{turn.code}\n```"
                )
            messages.append({"role": "assistant", "content": assistant_text})
    messages.append({"role": "user", "content": user_msg})

    client = llm.client
    message = await client.messages.create(
        model=llm.model_for(FAST),
        # Generous ceiling so non-trivial steps (cv2 pipelines, multi-stage
        # data shaping, refined code that returns the full updated source)
        # aren't truncated mid-function. Billing is per emitted token, so
        # leaving headroom costs nothing when the response is shorter.
        max_tokens=8192,
        system=system,
        messages=messages,
    )

    raw = response_text(message).strip()

    # Split the response into prose explanation + Python code. New format:
    # the model emits a brief explanation followed by a ```python fenced
    # block. Legacy fallback: if there's no fence (older system prompt or
    # prompt regression), treat the whole thing as code with no explanation.
    import re as _re
    fence_match = _re.search(r"```(?:python|py)?\s*\n(.*?)\n?```", raw, _re.DOTALL)
    if fence_match:
        code = fence_match.group(1).strip()
        explanation = (raw[:fence_match.start()] + raw[fence_match.end():]).strip()
    else:
        code = raw
        explanation = ""

    return GeneratePythonResponse(code=code, explanation=explanation)


# ── Inline Python edit (Copilot-style Ctrl+K) ─────────────────────────────────

class InlinePythonRequest(BaseModel):
    """Body for the inline-edit endpoint used by the Debug modal's CodeMirror
    Ctrl+K prompt. The frontend sends the full editor content + a cursor /
    selection range + a natural-language instruction. We return ONLY the
    replacement snippet, which the editor splices over the selection.

    `context` switches the system prompt and the permission check:
      - "workflow" (default): runs inside a workflow Python step. Pre-bound
        globals include `record`, `context`, `query_table`, `get_record`.
        Permission: workflow:edit.
      - "tool": runs inside a user-defined tool. Pre-bound globals are
        `input`, `result`, `secrets`. Permission: tool:edit."""
    prompt: str
    full_code: str
    selection_start: int  # 0-based char offset into full_code
    selection_end: int    # exclusive; equals selection_start for an empty cursor
    trigger_type: str | None = None
    table_fields: list[str] = []
    context: str = "workflow"            # "workflow" | "tool"
    secret_names: list[str] = []          # names only — values stay server-side
    input_schema: dict | None = None      # for context=tool — JSON Schema of input


class InlinePythonResponse(BaseModel):
    snippet: str


@router.post("/apps/{app_id}/ai/inline-python", response_model=InlinePythonResponse, tags=["ai"])
async def inline_python_edit(
    app_id: str,
    data: InlinePythonRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _: Annotated[AppMembership, Depends(require_app_member)],
) -> InlinePythonResponse:
    """Generate a small Python snippet to replace the selected text in the
    Debug modal's code editor — same sandbox / pre-injected variables as the
    main generate endpoint, but returns just the replacement instead of the
    whole file. Used by the Ctrl+K inline prompt."""
    ctx_kind = (data.context or "workflow").lower()
    if ctx_kind not in ("workflow", "tool"):
        ctx_kind = "workflow"
    perm_resource = "tool" if ctx_kind == "tool" else "workflow"
    if not await PermissionService(db).check_permission(current_user.id, app_id, perm_resource, "edit"):
        raise ForbiddenError(f"You do not have permission to edit {perm_resource}s in this app")

    llm = await resolve_llm(db, app_id)

    # Slice the editor content the same way the frontend will splice the
    # result back in. `selection` may be empty (cursor-only) → AI inserts at
    # the cursor instead of replacing.
    fc = data.full_code or ""
    s = max(0, min(data.selection_start, len(fc)))
    e = max(s, min(data.selection_end, len(fc)))
    before = fc[:s]
    selection = fc[s:e]
    after = fc[e:]

    field_ctx = (
        f"\nThe record has these fields: {', '.join(data.table_fields)}." if data.table_fields else ""
    )
    trigger_ctx = (
        f"\nThis workflow is triggered by: {data.trigger_type.replace('_', ' ')}." if data.trigger_type else ""
    )
    secret_ctx = (
        f"\nSecrets configured for this app (read with `secrets.get(\"NAME\")`): {', '.join(data.secret_names)}."
        if data.secret_names else ""
    )
    input_schema_ctx = ""
    if ctx_kind == "tool" and data.input_schema:
        try:
            import json as _json
            input_schema_ctx = (
                "\nThe tool's input_schema (the shape of `input`):\n"
                f"{_json.dumps(data.input_schema, indent=2)}"
            )
        except Exception:
            input_schema_ctx = ""

    if ctx_kind == "tool":
        system = (
            "You are an inline Python code-editing assistant for a user-defined tool in Pike. "
            "The user has selected (or placed their cursor in) part of an existing tool body "
            "and is asking for a focused edit. You must return ONLY the replacement snippet — "
            "no markdown fences, no prose, no explanations, no surrounding code.\n\n"
            "PRE-INJECTED GLOBALS (use directly, no import needed):\n"
            "  input        – dict of arguments the agent passed (shape = the tool's input_schema).\n"
            "  result       – the variable you MUST assign to in order to return data from the tool.\n"
            "                 Must be JSON-serializable (dict / list / str / number / bool / None).\n"
            "  secrets      – read-only bag of the app's encrypted secrets. Use\n"
            "                 `token = secrets.get(\"NAME\")` to fetch a secret value, or\n"
            "                 `secrets[\"NAME\"]` to raise KeyError if missing. NEVER put API\n"
            "                 keys into input_schema — read them from `secrets` instead.\n"
            "  base64, re, io, json, datetime, math, random, string, time, collections,\n"
            "  dataclasses, itertools, functools, zlib, struct – pre-bound for convenience.\n"
            "Any other module installed in the backend env is importable via `import …` "
            "(e.g. `import requests`, `import httpx`, `import hashlib`).\n\n"
            "Rules:\n"
            "- Match the indentation level of the surrounding code shown to you.\n"
            "- Do not duplicate code that already exists in BEFORE or AFTER.\n"
            "- Preserve any imports / setup the surrounding code expects.\n"
            "- When the request mentions an API key / token / credential, read it from\n"
            "  `secrets.get(\"NAME\")`. Use a secret name from the app-configured list when\n"
            "  one matches; otherwise pick a clear UPPER_SNAKE name and assume the user\n"
            "  will create it.\n"
            "- Return raw code only; the editor will paste it verbatim into the gap."
        )
    else:
        system = (
            "You are an inline Python code-editing assistant for a workflow step in Pike. "
        "The user has selected (or placed their cursor in) part of an existing Python "
        "script and is asking for a focused edit. You must return ONLY the replacement "
        "snippet — no markdown fences, no prose, no explanations, no surrounding code.\n\n"
        "PRE-INJECTED VARIABLES (use directly, no import needed):\n"
        "  record       – dict of the triggering record's fields. Same as `{{trigger.field}}`\n"
        "                 in non-code fields. Use record['field_name'].\n"
        "  context      – mutable dict shared across all steps in this run. Read prior-step\n"
        "                 outputs, write keys for downstream steps. Avoid keys starting with `_`.\n"
        "  query_table  – function: list records from any table in this app.\n"
        "                 Signature: query_table(table, *, filter_col=None, filter_val=None,\n"
        "                                        limit=100, offset=0, sort_col=None, sort_dir='asc')\n"
        "                 `table` is the table name (case-insensitive) or its UUID.\n"
        "                 Returns list[dict]. Example:\n"
        "                     poles = query_table('poles', filter_col='status', filter_val='active', limit=500)\n"
        "                     for p in poles:\n"
        "                         print(p['pole_number'])\n"
        "  get_record   – function: fetch one record by id. Returns dict or None.\n"
        "                 Signature: get_record(table, record_id)\n"
        "                 Example: parent = get_record('jobs', record['job_id'])\n"
        "  FPDF, cv2, np, io, dataclasses, base64, re, json, datetime, math, random,\n"
        "  string, time, collections, itertools, functools, zlib, struct – pre-bound.\n"
        "Any other module installed in the backend env is importable via `import …`.\n\n"
        "Rules:\n"
        "- Match the indentation level of the surrounding code shown to you.\n"
        "- Do not duplicate code that already exists in BEFORE or AFTER.\n"
        "- Preserve any imports / setup the surrounding code expects.\n"
        "- Return raw code only; the editor will paste it verbatim into the gap."
    )

    extra_ctx = f"{trigger_ctx}{field_ctx}{secret_ctx}{input_schema_ctx}"
    if selection.strip():
        user_msg = (
            f"BEFORE:\n```python\n{before}```\n\n"
            f"SELECTION (replace this):\n```python\n{selection}```\n\n"
            f"AFTER:\n```python\n{after}```\n\n"
            f"Instruction:{extra_ctx} {data.prompt}\n\n"
            "Return ONLY the new code that should take the place of SELECTION."
        )
    else:
        # Cursor-only — insert new code at the cursor position.
        user_msg = (
            f"BEFORE (code before the cursor):\n```python\n{before}```\n\n"
            f"AFTER (code after the cursor):\n```python\n{after}```\n\n"
            f"Instruction:{extra_ctx} {data.prompt}\n\n"
            "Return ONLY the new code that should be inserted at the cursor."
        )

    client = llm.client
    message = await client.messages.create(
        model=llm.model_for(FAST),
        max_tokens=4096,
        system=system,
        messages=[{"role": "user", "content": user_msg}],
    )

    raw = response_text(message).strip()
    # Strip stray fences in case the model ignored the "no fences" rule.
    import re as _re
    fence_match = _re.search(r"```(?:python|py)?\s*\n(.*?)\n?```", raw, _re.DOTALL)
    snippet = fence_match.group(1) if fence_match else raw

    return InlinePythonResponse(snippet=snippet)


# ── Validation SQL generation ─────────────────────────────────────────────────

class GenerateValidationSQLRequest(BaseModel):
    prompt: str
    table_fields: list[dict[str, str]] = []  # [{name, field_type}, ...]


class GenerateValidationSQLResponse(BaseModel):
    query: str


class ValidationSqlChatMessage(BaseModel):
    role: str  # 'user' | 'assistant'
    content: str


class ValidationSqlChatRequest(BaseModel):
    """Iterative AI chat for refining a validation rule's SQL.

    `messages` is the full conversation so far (oldest first). Each user
    turn typically asks for a refinement ("tighten the regex", "exclude
    soft-deleted rows", "explain what this does"). The assistant replies
    with a SQL block + optional explanation; the frontend extracts the
    SQL when the user clicks Apply.
    """
    messages: list[ValidationSqlChatMessage]
    table_fields: list[dict[str, str]] = []
    current_sql: str | None = None  # the SQL currently in the editor, for context


class ValidationSqlChatResponse(BaseModel):
    reply: str          # full assistant reply (may include markdown + explanation)
    extracted_sql: str  # best-effort SQL block extracted from the reply (empty if none)


@router.post("/apps/{app_id}/ai/generate-validation-sql", response_model=GenerateValidationSQLResponse, tags=["ai"])
async def generate_validation_sql(
    app_id: str,
    data: GenerateValidationSQLRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _: Annotated[AppMembership, Depends(require_app_member)],
) -> GenerateValidationSQLResponse:
    """Generate a validation SQL query from a natural-language description."""
    await _require_ai_run(db, current_user.id, app_id)
    llm = await resolve_llm(db, app_id)

    field_lines = "\n".join(
        f"  - {f['name']} ({f.get('field_type', 'text')})"
        for f in data.table_fields
    ) if data.table_fields else "  (no fields provided)"

    system = (
        "You are a SQL query generator for a data validation system called Pike.\n\n"
        "Your job is to write a single SQL SELECT query that is used as a validation rule.\n"
        "The rule FAILS (blocks the save) if the query returns ANY rows.\n\n"
        "CONVENTIONS:\n"
        "  - Use {table} as a placeholder for the physical table name — do NOT substitute a real name.\n"
        "  - Bind the current record's field values as named SQL parameters using :field_name syntax.\n"
        "  - Use :id for the record being saved (useful to exclude it from aggregates: AND id != :id).\n"
        "  - Write standard SQL compatible with both SQLite and PostgreSQL.\n"
        "  - Keep the query concise — one SELECT, no CTEs unless genuinely needed.\n\n"
        "OUTPUT:\n"
        "  - Return ONLY the raw SQL query — no markdown fences, no explanation, no semicolon at end.\n\n"
        "EXAMPLES:\n"
        "  Prevent duplicate email:\n"
        "    SELECT 1 FROM {table} WHERE email = :email AND id != :id\n\n"
        "  No overlapping date ranges per project:\n"
        "    SELECT 1 FROM {table} WHERE project_id = :project_id AND id != :id\n"
        "      AND start_date < :end_date AND end_date > :start_date\n\n"
        "  Budget cap per department:\n"
        "    SELECT 1 FROM {table} WHERE department_id = :department_id\n"
        "      HAVING SUM(amount) + :amount > 50000\n"
    )

    user_msg = (
        f"Table fields:\n{field_lines}\n\n"
        f"Write a validation SQL query that enforces:\n{data.prompt}"
    )

    client = llm.client
    message = await client.messages.create(
        model=llm.model_for(FAST),
        max_tokens=512,
        system=system,
        messages=[{"role": "user", "content": user_msg}],
    )

    raw = response_text(message)
    import re as _re
    query = _re.sub(r"^```(?:sql)?\n?", "", raw.strip())
    query = _re.sub(r"\n?```$", "", query).strip()

    return GenerateValidationSQLResponse(query=query)


# ── Field-assignment formula: AI generation + validation ─────────────────────
# Powers the Rules page "field assignment" editor: the user describes the
# formula in plain English, the AI drafts a Pike formula expression, and it is
# validated (syntax + field refs + dummy eval) so the editor only enables Save
# when the expression is correct.

class GenerateFormulaRequest(BaseModel):
    prompt: str
    table_fields: list[dict[str, str]] = []  # [{name, field_type}, ...]
    target_field: str | None = None          # the column this formula assigns to


class ValidateFormulaRequest(BaseModel):
    expression: str
    table_fields: list[dict[str, str]] = []


class FormulaResponse(BaseModel):
    expression: str
    valid: bool
    error: str | None = None
    sample_result: Any | None = None  # value produced for a representative sample row


def _sample_row(table_fields: list[dict[str, str]]) -> dict[str, Any]:
    """Build a representative record so a valid formula yields a non-trivial
    preview value (numbers → 2, text → "Sample", etc.) instead of all-None."""
    row: dict[str, Any] = {}
    for f in table_fields:
        name = f.get("name")
        if not name:
            continue
        t = (f.get("field_type") or "text").lower()
        if t in ("integer", "int", "number", "decimal", "float", "currency", "money", "smallint", "bigint"):
            row[name] = 2
        elif t in ("boolean", "checkbox", "bool"):
            row[name] = True
        elif t == "date":
            row[name] = "2026-01-01"
        elif t in ("datetime", "timestamp", "timestamptz"):
            row[name] = "2026-01-01T00:00:00"
        else:
            row[name] = "Sample"
    return row


def _validate_formula_payload(expression: str, table_fields: list[dict[str, str]]) -> FormulaResponse:
    """Validate an expression and, when valid, evaluate it against a sample row
    to surface a preview value. Pure (no LLM) — shared by both endpoints."""
    from app.services.formula_service import evaluate_formula_verbose, validate_formula

    field_names = [f["name"] for f in table_fields if f.get("name")]
    ok, err = validate_formula(expression, field_names)
    if not ok:
        return FormulaResponse(expression=expression, valid=False, error=err)
    sample_result, eval_err = evaluate_formula_verbose(expression, _sample_row(table_fields))
    # An eval error against the sample row means the expression isn't reliably
    # correct even though its syntax/refs check out — treat it as invalid.
    if eval_err:
        return FormulaResponse(expression=expression, valid=False, error=eval_err)
    return FormulaResponse(expression=expression, valid=True, sample_result=sample_result)


_FORMULA_SYSTEM = (
    "You generate formula expressions for a low-code platform called Pike.\n\n"
    "SYNTAX:\n"
    "  - Reference a column with curly braces: {column_name} (names are case-insensitive).\n"
    "  - Operators: + - * / // % ** and comparisons == != < <= > >= and the keywords and/or/not.\n"
    "  - '+' concatenates when either side is text, adds when both are numeric.\n"
    "  - Wrap text columns that hold numbers in NUMBER({col}) before doing math.\n"
    "  - String literals use double quotes: \"text\".\n\n"
    "FUNCTIONS (only these):\n"
    "  Text: CONCAT, UPPER, LOWER, TRIM, LEFT, RIGHT, MID, LEN, REPLACE, TEXT\n"
    "  Math: ROUND, FLOOR, CEIL, ABS, MAX, MIN, SUM, NUMBER\n"
    "  Logic: IF, AND, OR, NOT, ISBLANK, COALESCE, BOOL\n"
    "  Date: TODAY, NOW, DAYS_BETWEEN, YEAR, MONTH, DAY\n\n"
    "RULES:\n"
    "  - Use ONLY the columns provided; never invent column names.\n"
    "  - Return ONLY the raw expression — no markdown fences, no explanation, no trailing semicolon.\n\n"
    "EXAMPLES:\n"
    "  total cost = quantity times unit price:\n"
    "    COALESCE(NUMBER({quantity}),0) * COALESCE(NUMBER({unit_price}),0)\n"
    "  full name:\n"
    "    {first_name} + \" \" + {last_name}\n"
    "  discounted price when flagged:\n"
    "    IF({on_sale}, {price} * 0.9, {price})\n"
)


def _strip_fences(raw: str) -> str:
    import re as _re
    out = _re.sub(r"^```(?:[a-zA-Z]*)?\n?", "", raw.strip())
    return _re.sub(r"\n?```$", "", out).strip()


@router.post("/apps/{app_id}/ai/generate-formula", response_model=FormulaResponse, tags=["ai"])
async def generate_formula(
    app_id: str,
    data: GenerateFormulaRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _: Annotated[AppMembership, Depends(require_app_member)],
) -> FormulaResponse:
    """Draft a Pike formula expression from a natural-language description, then
    validate it so the caller knows whether it's safe to save."""
    await _require_ai_run(db, current_user.id, app_id)
    llm = await resolve_llm(db, app_id)

    field_lines = "\n".join(
        f"  - {f['name']} ({f.get('field_type', 'text')})" for f in data.table_fields
    ) if data.table_fields else "  (no columns provided)"
    target = f"\nThe formula assigns to the column: {data.target_field}\n" if data.target_field else ""
    user_msg = (
        f"Available columns:\n{field_lines}\n{target}\n"
        f"Write a Pike formula expression that computes:\n{data.prompt}"
    )

    client = llm.client
    message = await client.messages.create(
        model=llm.model_for(FAST),
        max_tokens=512,
        system=_FORMULA_SYSTEM,
        messages=[{"role": "user", "content": user_msg}],
    )
    expression = _strip_fences(response_text(message))
    return _validate_formula_payload(expression, data.table_fields)


@router.post("/apps/{app_id}/ai/validate-formula", response_model=FormulaResponse, tags=["ai"])
async def validate_formula_endpoint(
    app_id: str,
    data: ValidateFormulaRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _: Annotated[AppMembership, Depends(require_app_member)],
) -> FormulaResponse:
    """Validate a formula expression (syntax, field references, sample eval)
    without invoking the LLM — used to gate the Save button as the user edits."""
    return _validate_formula_payload(data.expression, data.table_fields)


@router.post("/apps/{app_id}/ai/validation-sql-chat", response_model=ValidationSqlChatResponse, tags=["ai"])
async def validation_sql_chat(
    app_id: str,
    data: ValidationSqlChatRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _: Annotated[AppMembership, Depends(require_app_member)],
) -> ValidationSqlChatResponse:
    """Iterative chat for refining a validation rule's SQL.

    Unlike the one-shot `generate-validation-sql`, this endpoint takes the
    whole conversation history so the model can refine prior drafts
    ("tighten that", "also exclude soft-deleted rows", "explain what this
    does"). The current SQL in the editor is included as context so the
    model knows what's already there.
    """
    await _require_ai_run(db, current_user.id, app_id)
    llm = await resolve_llm(db, app_id)

    field_lines = "\n".join(
        f"  - {f['name']} ({f.get('field_type', 'text')})"
        for f in data.table_fields
    ) if data.table_fields else "  (no fields provided)"

    # Same conventions as generate-validation-sql, but the system prompt
    # makes the iterative contract explicit (give explanation + SQL block
    # rather than raw SQL only, so the user can ask follow-up questions).
    system = (
        "You are a SQL assistant for Pike's validation rules engine. The user is "
        "iterating on a validation predicate — answer follow-up questions and "
        "draft refined SQL on request.\n\n"
        "CONVENTIONS for any SQL you produce:\n"
        "  - Use `{table}` as a placeholder for the physical table name.\n"
        "  - Bind row values as `:field_name`; `:id` is the record being saved.\n"
        "  - The predicate FAILS when it returns rows (rows = failures).\n"
        "  - Standard SQL compatible with Postgres + SQLite.\n"
        "  - Single SELECT; no DDL, no CTEs unless necessary.\n\n"
        "FORMAT:\n"
        "  - When proposing SQL, wrap it in a fenced ```sql block so the UI can\n"
        "    extract it cleanly. Add a one-paragraph explanation above the block.\n"
        "  - When the user asks a question (explain / why / what does X do), answer\n"
        "    directly without proposing new SQL unless they ask for one.\n\n"
        f"CURRENT TABLE FIELDS:\n{field_lines}\n\n"
        f"CURRENT SQL IN THE EDITOR (the predicate so far — may be empty):\n"
        f"```sql\n{data.current_sql or '-- empty'}\n```"
    )

    if not data.messages:
        raise PikeException(
            code="EMPTY_CONVERSATION",
            message="At least one user message is required.",
            status_code=400,
        )

    # Filter to user/assistant turns; Anthropic rejects anything else.
    anthro_messages = [
        {"role": m.role, "content": m.content}
        for m in data.messages
        if m.role in ("user", "assistant") and m.content
    ]
    if not anthro_messages or anthro_messages[-1]["role"] != "user":
        raise PikeException(
            code="LAST_MUST_BE_USER",
            message="Conversation must end with a user message.",
            status_code=400,
        )

    client = llm.client
    message = await client.messages.create(
        model=llm.model_for(FAST),
        max_tokens=1024,
        system=system,
        messages=anthro_messages,
    )
    reply = response_text(message)

    # Extract the first SQL block if present. Tolerant of ```sql / ``` /
    # leading text. Empty string when the reply is pure explanation.
    import re as _re
    sql_match = _re.search(r"```(?:sql)?\s*\n(.*?)```", reply, _re.DOTALL | _re.IGNORECASE)
    extracted = sql_match.group(1).strip() if sql_match else ""

    return ValidationSqlChatResponse(reply=reply, extracted_sql=extracted)


# ── Build history ─────────────────────────────────────────────────────────────

@router.get("/apps/{app_id}/ai/build-history", response_model=list[AIBuildLogEntry], tags=["ai"])
async def ai_build_history(
    app_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _: Annotated[AppMembership, Depends(require_app_member)],
) -> list[AIBuildLogEntry]:
    """Return AI build history for an app, newest first."""
    # `ai_build_logs` is Tier B (d002). Nothing writes it any more — the rows
    # this reads are the legacy ones the sweeper moved with the app — but the
    # read still has to go to the shard they were moved to.
    from app.db.routing import data_db_for_app

    result = await (await data_db_for_app(db, app_id)).execute(
        select(AIBuildLog)
        .where(AIBuildLog.app_id == app_id)
        .order_by(AIBuildLog.created_at.desc())
        .limit(50)
    )
    logs = result.scalars().all()
    return [AIBuildLogEntry.model_validate(log) for log in logs]


# ── Voice-to-text form fill ───────────────────────────────────────────────────
# Maps a spoken transcript onto a form's fields by matching against field labels,
# returning {field_id: value}. Powers the form-level mic button. Online-only
# (needs the LLM); the frontend hides the mic offline / on unsupported browsers.

class VoiceFieldMeta(BaseModel):
    field_id: str
    label: str
    field_type: str           # one of the fillable scalar types
    options: list[str] = []   # non-empty only for select/multi_select if known


class ParseVoiceTranscriptRequest(BaseModel):
    transcript: str
    fields: list[VoiceFieldMeta]


class ParseVoiceTranscriptResponse(BaseModel):
    values: dict[str, str]    # field_id → value (string; client coerces per type)
    error: str | None = None


@router.post(
    "/apps/{app_id}/ai/parse-voice-transcript",
    response_model=ParseVoiceTranscriptResponse,
    tags=["ai"],
)
async def parse_voice_transcript(
    app_id: str,
    data: ParseVoiceTranscriptRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _: Annotated[AppMembership, Depends(require_app_member)],
) -> ParseVoiceTranscriptResponse:
    """Extract form field values from a spoken transcript via the LLM."""
    import json
    import re as _re

    # Voice fill is a step in filling/submitting a form → gate on form:run,
    # the same permission the submit path uses.
    if not await PermissionService(db).check_permission(current_user.id, app_id, "form", "run"):
        raise ForbiddenError("You do not have permission to submit forms")

    llm = await resolve_llm(db, app_id)

    if not data.transcript.strip() or not data.fields:
        return ParseVoiceTranscriptResponse(values={})

    field_lines = []
    for f in data.fields:
        opts = f", options: [{', '.join(repr(o) for o in f.options)}]" if f.options else ""
        field_lines.append(f'  {f.field_id}: "{f.label}" (type: {f.field_type}{opts})')
    fields_block = "\n".join(field_lines)

    system = (
        "You are a form-fill assistant. Given a spoken transcript and a list of form "
        "fields, extract the value for each field mentioned and return ONLY a JSON "
        "object keyed by field_id.\n\n"
        "Rules:\n"
        "- Include only fields whose values are clearly stated in the transcript. Omit "
        "fields not mentioned. Do NOT guess or infer values that aren't present.\n"
        "- date fields: normalize to ISO yyyy-mm-dd.\n"
        "- datetime fields: normalize to yyyy-mm-ddThh:mm (24-hour).\n"
        "- boolean fields: output the string \"true\" or \"false\".\n"
        "- number/currency fields: output digits and an optional decimal point only.\n"
        "- select fields: if options are provided, pick the closest matching option "
        "exactly as listed; if no options, use the spoken value as-is.\n"
        "- multi_select fields: comma-separate multiple matched options.\n"
        "- Output ONLY valid JSON — no markdown fences, no explanation, no extra keys."
    )
    user_msg = f'Fields:\n{fields_block}\n\nTranscript: "{data.transcript.strip()}"'

    client = llm.client
    message = await client.messages.create(
        model=llm.model_for(FAST),
        max_tokens=1024,
        system=system,
        messages=[{"role": "user", "content": user_msg}],
    )

    raw = response_text(message).strip()
    raw = _re.sub(r"^```(?:json)?\s*", "", raw, flags=_re.IGNORECASE)
    raw = _re.sub(r"\s*```$", "", raw)
    if not raw.startswith("{"):
        m = _re.search(r"\{.*\}", raw, _re.DOTALL)
        raw = m.group(0) if m else "{}"

    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return ParseVoiceTranscriptResponse(
            values={}, error="Could not understand the response. Please try again."
        )

    # Keep only string-coercible values whose key is a field we actually sent.
    known = {f.field_id for f in data.fields}
    values = {
        k: str(v)
        for k, v in (parsed.items() if isinstance(parsed, dict) else [])
        if isinstance(k, str) and k in known and v is not None and str(v).strip() != ""
    }
    return ParseVoiceTranscriptResponse(values=values)


# ── Models this app can use (every model picker) ─────────────────────────────


@router.get("/apps/{app_id}/ai/models", tags=["ai"])
async def list_app_models(
    app_id: str,
    _: Annotated[AppMembership, Depends(require_app_config_access)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict:
    """The models the agent / workflow / App Builder pickers offer for this app:
    live from Anthropic's Models API on Anthropic, the configured deployments on
    Azure AI Foundry. `default` is what an agent left on "App default" sends."""
    from app.llm.models import available_models
    try:
        llm = await resolve_llm(db, app_id)
    except PikeException as exc:
        return {"provider": None, "source": "unconfigured", "default": None, "fast_default": None,
                "choices": [], "error": exc.message}
    return await available_models(llm, app_id)


# ── App Builder model selection ────────────────────────────────────────────


class BuilderModelResponse(BaseModel):
    provider: str           # "anthropic" | "azure" | "azure_anthropic"
    current: str            # what a build turn will actually send
    choices: list[str]
    is_override: bool       # False when `current` is the provider default


class BuilderModelUpdate(BaseModel):
    # None clears the override and restores the provider default.
    model: str | None = None


async def _builder_model_state(db: AsyncSession, app_id: str) -> BuilderModelResponse:
    llm = await resolve_llm(db, app_id)
    choices = await builder_model.choices_for(db, app_id)
    override = await builder_model.get_override(db, app_id)
    # The same call the agent loop makes, so `current` is the string that will
    # really be sent rather than the agent row's seeded `model` — which is what
    # the chat header used to show, and was wrong on every Foundry app.
    current = llm.model_for(SMART, override=override)
    return BuilderModelResponse(
        provider=llm.name,
        current=current,
        # A default that isn't in the configured list still has to be shown, or
        # the dropdown would render with nothing selected.
        choices=choices if current in choices else [current, *choices],
        is_override=bool(override),
    )


@router.get("/apps/{app_id}/ai/builder-model", response_model=BuilderModelResponse, tags=["ai"])
async def get_builder_model(
    app_id: str,
    _: Annotated[AppMembership, Depends(require_app_config_access)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> BuilderModelResponse:
    """Which model the App Builder will send for this app, and the options."""
    return await _builder_model_state(db, app_id)


@router.put("/apps/{app_id}/ai/builder-model", response_model=BuilderModelResponse, tags=["ai"])
async def set_builder_model(
    app_id: str,
    data: BuilderModelUpdate,
    _: Annotated[AppMembership, Depends(require_app_config_access)],
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> BuilderModelResponse:
    """Choose the App Builder's model for this app.

    Gated on app admin, the same guard as the AI provider integration it depends
    on (`PUT /apps/{app_id}/integrations/{type}` → `is_app_admin`) — the choice
    is the app's, not a per-member preference, since it spends the app's AI
    budget and every builder sees the result.

    `require_app_config_access` alone is not that guard despite the name: it
    rejects nothing but portal-only members, so any ordinary member — including
    the built-in Contributor, whose whole definition is view+run — passed it and
    could repoint every App Builder turn in the app at the most expensive model.
    """
    if not await PermissionService(db).is_app_admin(current_user.id, app_id):
        raise ForbiddenError("Only app admins can change the App Builder's model")
    chosen = (data.model or "").strip() or None
    if chosen and chosen not in await builder_model.choices_for(db, app_id):
        raise PikeException(
            code="INVALID_MODEL",
            message=(
                f"{chosen!r} is not configured for this app. On Azure AI Foundry, add the "
                "deployment under App Settings → Integrations → AI Provider first."
            ),
            status_code=400,
        )
    await builder_model.set_override(db, app_id, chosen)
    await db.commit()
    return await _builder_model_state(db, app_id)
