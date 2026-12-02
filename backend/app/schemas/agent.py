from datetime import datetime
from typing import Any, Optional
from pydantic import BaseModel

from app.schemas.tool import ToolResponse


class AgentCreate(BaseModel):
    name: str
    description: Optional[str] = None
    system_prompt: Optional[str] = None
    model: str = "claude-haiku-4-5-20251001"
    max_tokens: int = 2048


class AgentUpdate(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    system_prompt: Optional[str] = None
    model: Optional[str] = None
    max_tokens: Optional[int] = None


class AgentResponse(BaseModel):
    id: str
    app_id: Optional[str] = None
    is_system: bool = False
    name: str
    description: Optional[str] = None
    system_prompt: Optional[str] = None
    model: str
    max_tokens: int
    tools: list[ToolResponse] = []
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class AgentSetToolsRequest(BaseModel):
    tool_ids: list[str] = []


class AgentSetMcpServersRequest(BaseModel):
    mcp_server_ids: list[str] = []


class AgentAttachment(BaseModel):
    name: str
    type: str  # MIME, e.g. "text/csv", "image/png", "application/pdf"
    data: str  # base64-encoded content (no `data:` prefix)


class AgentInvokeRequest(BaseModel):
    input: str
    extra_context: Optional[dict[str, Any]] = None
    attachments: list[AgentAttachment] = []
    # None = Auto (user-tool calls run in-process). A runtime id offloads this
    # run's user-tool calls to that worker. On a published page this is the
    # builder-locked runtime baked into the agent widget config.
    runtime_id: Optional[str] = None
    # Conversation/session this message belongs to. The chat UI generates a
    # fresh id per new chat; messages are persisted + replayed within it.
    session_id: Optional[str] = None
    # When True the agent returns a plain-text plan of what it would do without
    # executing any tools. The frontend shows this as a consent card; on approval
    # it re-invokes with plan_only=False to actually execute.
    plan_only: bool = False


class AgentInvokeResponse(BaseModel):
    response: str
    input_tokens: int
    output_tokens: int
    # Tokens consumed by this turn (input + output), so the chat UI can render a
    # live counter.
    tokens_used: int = 0
    # "complete" | "paused". A paused turn ran out of room (the iteration cap, or
    # a reply truncated at the output ceiling) — `done_items`/`pending_items`
    # tell the user where it got to so they can ask it to continue.
    status: str = "complete"
    pause_reason: Optional[str] = None
    done_items: list[str] = []
    pending_items: list[str] = []
    tool_calls: list[dict[str, Any]] = []


class AgentChatMessageResponse(BaseModel):
    id: str
    role: str
    content: str
    tool_calls: Optional[list[dict[str, Any]]] = None
    input_tokens: Optional[int] = None
    output_tokens: Optional[int] = None
    created_at: datetime
    # Author of the turn. Only meaningful for shared (app-level) agents like the
    # App Builder, where the transcript mixes turns from several teammates — the
    # UI labels turns whose user_id isn't the reader's.
    user_id: Optional[str] = None
    author_name: Optional[str] = None

    model_config = {"from_attributes": True}


class AgentChatHistoryResponse(BaseModel):
    messages: list[AgentChatMessageResponse] = []


class AgentChatSessionResponse(BaseModel):
    session_id: Optional[str] = None  # None = legacy pre-sessions conversation
    title: str                        # first user message (truncated)
    message_count: int
    updated_at: datetime
    # Who opened the conversation. On a shared agent the history panel lists
    # teammates' conversations too, so the panel shows whose each one is.
    started_by: Optional[str] = None
    started_by_name: Optional[str] = None


class AgentChatSessionsResponse(BaseModel):
    sessions: list[AgentChatSessionResponse] = []
