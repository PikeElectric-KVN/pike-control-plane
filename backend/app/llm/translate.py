"""Anthropic ⇄ OpenAI translation for the Azure AI Foundry provider.

Every AI call site in this repo speaks Anthropic's message shape — content
blocks, `tool_use`/`tool_result` pairs, `system=` as a kwarg, `stop_reason`,
`usage.input_tokens`. Rather than rewrite 16 call sites per provider, Azure gets
a client that *quacks like* `anthropic.AsyncAnthropic` and this module does the
translation at the boundary.

Everything here is pure: no network, no SDK objects constructed — which is what
makes it unit-testable (`qa/automation/backend/unit/test_llm_translate.py`).

The shims below deliberately expose the exact attribute surface the callers read:

    response.content[i].type / .text / .id / .name / .input
    response.usage.input_tokens / .output_tokens
    response.stop_reason
    event.type / event.delta.text / event.delta.partial_json / event.usage.output_tokens
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

__all__ = [
    "UnsupportedContentError",
    "Usage", "TextBlock", "ToolUseBlock", "Message",
    "to_openai_messages", "to_openai_tools", "to_openai_tool_choice",
    "from_openai_completion", "map_stop_reason",
    "StreamAccumulator",
]


class UnsupportedContentError(ValueError):
    """A content block that has no Azure/OpenAI chat-completions equivalent."""


# ── Anthropic-shaped response shims ────────────────────────────────────────

@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0


@dataclass
class TextBlock:
    text: str
    type: str = "text"


@dataclass
class ToolUseBlock:
    id: str
    name: str
    input: dict
    type: str = "tool_use"


@dataclass
class Message:
    content: list[Any] = field(default_factory=list)
    usage: Usage = field(default_factory=Usage)
    stop_reason: str | None = None
    role: str = "assistant"
    model: str | None = None
    type: str = "message"


# ── Streaming event shims ──────────────────────────────────────────────────

@dataclass
class TextDelta:
    text: str
    type: str = "text_delta"


@dataclass
class JsonDelta:
    partial_json: str
    type: str = "input_json_delta"


@dataclass
class ContentBlockDeltaEvent:
    delta: Any
    index: int = 0
    type: str = "content_block_delta"


@dataclass
class MessageDeltaEvent:
    usage: Usage
    type: str = "message_delta"


# ── Request: Anthropic → OpenAI ────────────────────────────────────────────

def _system_text(system: Any) -> str:
    """`system` is a plain string everywhere in this repo, but Anthropic also
    allows a block list — accept both."""
    if not system:
        return ""
    if isinstance(system, str):
        return system
    return "\n".join(
        b.get("text", "") for b in system if isinstance(b, dict) and b.get("type") == "text"
    ).strip()


def _image_url(block: dict) -> str:
    source = block.get("source") or {}
    stype = source.get("type")
    if stype == "base64":
        media_type = source.get("media_type") or "image/png"
        return f"data:{media_type};base64,{source.get('data', '')}"
    if stype == "url":
        return str(source.get("url") or "")
    raise UnsupportedContentError(
        "Azure AI Foundry cannot read images uploaded to the Anthropic Files API. "
        "Attach an image under 5 MB instead."
    )


def _tool_result_text(block: dict) -> str:
    """`tool_result.content` is a string everywhere in the agent loop
    (`_serialize_tool_output`), but the Anthropic API also allows a block list."""
    content = block.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(
            b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text"
        )
    return "" if content is None else json.dumps(content, default=str)


def to_openai_messages(messages: list[dict], system: Any = None) -> list[dict]:
    """Translate an Anthropic message list (+ `system` kwarg) to OpenAI's.

    Two structural differences do the real work here:
      • Anthropic carries the system prompt as a separate kwarg; OpenAI wants a
        leading `system` message.
      • Anthropic packs tool results as blocks inside the *next user message*;
        OpenAI wants one `{"role": "tool"}` message per result, immediately
        after the assistant message that requested them. Ordering is preserved
        because the tool messages are emitted before any remaining user text.
    """
    out: list[dict] = []
    sys_text = _system_text(system)
    if sys_text:
        out.append({"role": "system", "content": sys_text})

    for m in messages or []:
        role = m.get("role") or "user"
        content = m.get("content")

        if isinstance(content, str):
            out.append({"role": role, "content": content})
            continue

        parts: list[dict] = []
        tool_calls: list[dict] = []
        tool_msgs: list[dict] = []

        for block in content or []:
            if not isinstance(block, dict):
                continue
            btype = block.get("type")
            if btype == "text":
                parts.append({"type": "text", "text": block.get("text") or ""})
            elif btype == "image":
                parts.append({"type": "image_url", "image_url": {"url": _image_url(block)}})
            elif btype == "tool_use":
                tool_calls.append({
                    "id": block.get("id") or "",
                    "type": "function",
                    "function": {
                        "name": block.get("name") or "",
                        "arguments": json.dumps(block.get("input") or {}, default=str),
                    },
                })
            elif btype == "tool_result":
                tool_msgs.append({
                    "role": "tool",
                    "tool_call_id": block.get("tool_use_id") or "",
                    "content": _tool_result_text(block),
                })
            elif btype == "document":
                raise UnsupportedContentError(
                    "Azure AI Foundry chat deployments cannot read PDF attachments directly. "
                    "Enable Azure Document Intelligence on the Azure OpenAI integration so the "
                    "text is extracted first."
                )

        if role == "assistant":
            text = "".join(p["text"] for p in parts if p.get("type") == "text")
            msg: dict[str, Any] = {"role": "assistant", "content": text or None}
            if tool_calls:
                msg["tool_calls"] = tool_calls
            elif not text:
                msg["content"] = ""  # a bare assistant turn still needs content
            out.append(msg)
        else:
            out.extend(tool_msgs)
            if parts:
                # A single text part can go as a plain string — smaller payload,
                # and some deployments are fussy about block lists.
                if len(parts) == 1 and parts[0].get("type") == "text":
                    out.append({"role": role, "content": parts[0]["text"]})
                else:
                    out.append({"role": role, "content": parts})

    return out


def to_openai_tools(tools: list[dict] | None) -> list[dict] | None:
    if not tools:
        return None
    return [
        {
            "type": "function",
            "function": {
                "name": t.get("name") or "",
                "description": t.get("description") or "",
                "parameters": t.get("input_schema") or {"type": "object", "properties": {}},
            },
        }
        for t in tools
    ]


def to_openai_tool_choice(tool_choice: Any) -> Any:
    """Anthropic's `{"type": "none"}` (used by the App Builder's plan-only mode)
    becomes OpenAI's bare `"none"`."""
    if tool_choice is None:
        return None
    if isinstance(tool_choice, str):
        return tool_choice
    ttype = tool_choice.get("type")
    if ttype in ("none", "auto", "required"):
        return ttype
    if ttype == "any":
        return "required"
    if ttype == "tool":
        return {"type": "function", "function": {"name": tool_choice.get("name") or ""}}
    return None


# ── Response: OpenAI → Anthropic ───────────────────────────────────────────

_STOP_REASONS = {
    "stop": "end_turn",
    "tool_calls": "tool_use",
    "function_call": "tool_use",
    "length": "max_tokens",
    "content_filter": "end_turn",
}


def map_stop_reason(finish_reason: str | None) -> str | None:
    if not finish_reason:
        return None
    return _STOP_REASONS.get(finish_reason, "end_turn")


def _parse_arguments(raw: Any) -> dict:
    """Tool arguments arrive as a JSON *string*. A model can emit malformed JSON;
    returning `{}` lets the tool handler produce a readable error instead of the
    whole turn exploding."""
    if isinstance(raw, dict):
        return raw
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except (ValueError, TypeError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _usage_from(obj: Any) -> Usage:
    usage = getattr(obj, "usage", None)
    if usage is None:
        return Usage()
    return Usage(
        input_tokens=int(getattr(usage, "prompt_tokens", 0) or 0),
        output_tokens=int(getattr(usage, "completion_tokens", 0) or 0),
    )


def from_openai_completion(completion: Any) -> Message:
    choices = getattr(completion, "choices", None) or []
    blocks: list[Any] = []
    finish_reason = None

    if choices:
        choice = choices[0]
        finish_reason = getattr(choice, "finish_reason", None)
        msg = getattr(choice, "message", None)
        text = getattr(msg, "content", None) if msg is not None else None
        if text:
            blocks.append(TextBlock(text=text))
        for tc in (getattr(msg, "tool_calls", None) or []):
            fn = getattr(tc, "function", None)
            blocks.append(ToolUseBlock(
                id=getattr(tc, "id", "") or "",
                name=(getattr(fn, "name", "") or "") if fn is not None else "",
                input=_parse_arguments(getattr(fn, "arguments", None) if fn is not None else None),
            ))

    if not blocks:
        # Keep the shim's contract of never handing back an empty content list
        # (callers read text via `app.llm.response_text`, which tolerates it,
        # but a 1-block minimum keeps this Message shaped like the real API's).
        blocks.append(TextBlock(text=""))

    return Message(
        content=blocks,
        usage=_usage_from(completion),
        stop_reason=map_stop_reason(finish_reason),
        model=getattr(completion, "model", None),
    )


# ── Streaming ──────────────────────────────────────────────────────────────

class StreamAccumulator:
    """Folds OpenAI stream chunks into Anthropic-shaped events + a final message.

    The agent loop's live token counter estimates from *both* text deltas and
    tool-call argument deltas ([agent_loop_service.py] `_CHARS_PER_TOKEN`), so
    both are surfaced as `content_block_delta` — text via `delta.text`, tool
    arguments via `delta.partial_json`, exactly as the Anthropic SDK does.
    """

    def __init__(self) -> None:
        self.text_parts: list[str] = []
        self.tool_calls: dict[int, dict[str, str]] = {}
        self.finish_reason: str | None = None
        self.usage = Usage()
        self.model: str | None = None

    def add_chunk(self, chunk: Any) -> list[Any]:
        """Return the Anthropic-shaped events this chunk produces (often none —
        the final usage-only chunk carries no choices)."""
        events: list[Any] = []

        if getattr(chunk, "model", None):
            self.model = chunk.model

        # `stream_options={"include_usage": True}` appends a usage-only chunk.
        if getattr(chunk, "usage", None) is not None:
            self.usage = _usage_from(chunk)
            events.append(MessageDeltaEvent(usage=self.usage))

        for choice in (getattr(chunk, "choices", None) or []):
            if getattr(choice, "finish_reason", None):
                self.finish_reason = choice.finish_reason
            delta = getattr(choice, "delta", None)
            if delta is None:
                continue

            text = getattr(delta, "content", None)
            if text:
                self.text_parts.append(text)
                events.append(ContentBlockDeltaEvent(delta=TextDelta(text=text)))

            for tc in (getattr(delta, "tool_calls", None) or []):
                index = int(getattr(tc, "index", 0) or 0)
                slot = self.tool_calls.setdefault(index, {"id": "", "name": "", "args": ""})
                if getattr(tc, "id", None):
                    slot["id"] = tc.id
                fn = getattr(tc, "function", None)
                if fn is None:
                    continue
                if getattr(fn, "name", None):
                    slot["name"] += fn.name
                args = getattr(fn, "arguments", None)
                if args:
                    slot["args"] += args
                    events.append(ContentBlockDeltaEvent(delta=JsonDelta(partial_json=args)))

        return events

    def final_message(self) -> Message:
        blocks: list[Any] = []
        text = "".join(self.text_parts)
        if text:
            blocks.append(TextBlock(text=text))
        for _, slot in sorted(self.tool_calls.items()):
            blocks.append(ToolUseBlock(
                id=slot["id"],
                name=slot["name"],
                input=_parse_arguments(slot["args"]),
            ))
        if not blocks:
            blocks.append(TextBlock(text=""))
        return Message(
            content=blocks,
            usage=self.usage,
            stop_reason=map_stop_reason(self.finish_reason),
            model=self.model,
        )
