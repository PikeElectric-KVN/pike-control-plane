"""Per-app LLM provider seam (Anthropic / Azure AI Foundry).

Call sites do:

    from app.llm import resolve_llm, SMART

    llm = await resolve_llm(self.db, app_id)
    resp = await llm.client.messages.create(
        model=llm.model_for(SMART), max_tokens=…, messages=…,
    )

`llm.client` is either a real `anthropic.AsyncAnthropic` or an Anthropic-shaped
facade over Azure AI Foundry, so the request/response code is identical either
way. See `provider.py` for resolution and `azure_client.py` for the facade.
"""
from app.llm.provider import (
    ANTHROPIC_FAST,
    ANTHROPIC_SMART,
    FAST,
    LLM,
    SMART,
    resolve_llm,
    response_text,
)

__all__ = [
    "LLM", "resolve_llm", "response_text",
    "FAST", "SMART", "ANTHROPIC_FAST", "ANTHROPIC_SMART",
]
