"""System tools: list knowledge bases + search one (RAG retrieval for agents).

Registered like every other system tool. `app_id` is the loop's URL-scoped,
immutable value — the retrieval SQL hard-filters on it, so an agent can never
read another app's chunks. An optional per-agent allow-list
(agent_knowledge_bases) narrows which KBs *within* the app are visible.

The intended flow is list-then-search: `list_knowledge_bases` returns the KBs
the agent may search, and `search_knowledge_base` requires one of their names.
"""
from __future__ import annotations

from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import PikeException, ValidationError
from app.models.agent_knowledge_base import AgentKnowledgeBase
from app.models.kb_document import KbDocument
from app.models.knowledge_base import KnowledgeBase
from app.services.knowledge_base_service import KnowledgeBaseService
from app.system_tools.registry import current_agent_id, register


async def _searchable_kbs(db: AsyncSession, app_id: str) -> list[KnowledgeBase]:
    """The KBs the driving agent may search WITHIN app_id (never wider):
    app-scoped, minus the document-template bank (purpose='templates' — its
    docs are never chunked or embedded, so searching it returns nothing),
    narrowed by the agent's allow-list when one exists."""
    allowed: set[str] | None = None
    agent_id = current_agent_id()
    if agent_id:
        links = (await db.execute(
            select(AgentKnowledgeBase.knowledge_base_id).where(AgentKnowledgeBase.agent_id == agent_id)
        )).scalars().all()
        if links:
            allowed = set(links)
    kbs = (await db.execute(
        select(KnowledgeBase)
        .where(KnowledgeBase.app_id == app_id, KnowledgeBase.purpose.is_distinct_from("templates"))
        .order_by(KnowledgeBase.created_at)
    )).scalars().all()
    return [kb for kb in kbs if allowed is None or kb.id in allowed]


def _available_note(kbs: list[KnowledgeBase]) -> str:
    if not kbs:
        return "This app has no searchable knowledge bases."
    names = ", ".join(f"'{kb.name}'" for kb in kbs)
    return f"Available knowledge bases: {names}."


@register("ai_builder.list_knowledge_bases")
async def list_knowledge_bases(
    *, db: AsyncSession, app_id: str, actor_id: str | None, input_data: dict,
) -> dict[str, Any]:
    """List this app's searchable knowledge bases (name, description, document
    count) so the caller can pick one to pass to search_knowledge_base."""
    kbs = await _searchable_kbs(db, app_id)
    counts: dict[str, int] = {}
    if kbs:
        # `kb_documents` is on the org's shard (migration d002); `db` is the
        # control session and has no copy of it.
        from app.db.routing import data_db_for_app

        counts = dict((await (await data_db_for_app(db, app_id)).execute(
            select(KbDocument.knowledge_base_id, func.count())
            .where(KbDocument.knowledge_base_id.in_([kb.id for kb in kbs]))
            .group_by(KbDocument.knowledge_base_id)
        )).all())
    return {
        "knowledge_bases": [
            {
                "name": kb.name,
                "description": kb.description,
                "document_count": int(counts.get(kb.id, 0)),
            }
            for kb in kbs
        ],
    }


@register("ai_builder.search_knowledge_base")
async def search_knowledge_base(
    *, db: AsyncSession, app_id: str, actor_id: str | None, input_data: dict,
) -> dict[str, Any]:
    """Search one of this app's knowledge bases for passages relevant to a
    query and return the top matches with their source titles (for citation)."""
    query = (input_data.get("query") or "").strip()
    if not query:
        raise ValidationError("search_knowledge_base requires a `query`.")
    top_k = min(max(int(input_data.get("top_k") or 5), 1), 20)
    kb_name = (input_data.get("knowledge_base_name") or "").strip()

    kbs = await _searchable_kbs(db, app_id)
    if not kb_name:
        raise ValidationError(
            f"search_knowledge_base requires a `knowledge_base_name`. {_available_note(kbs)}"
        )
    matched = [kb.id for kb in kbs if kb.name == kb_name]
    if not matched:
        return {
            "query": query,
            "results": [],
            "note": f"No knowledge base named '{kb_name}' is available to search "
                    f"in this app. {_available_note(kbs)}",
        }

    try:
        results = await KnowledgeBaseService(db).search(app_id, query, kb_ids=matched, top_k=top_k)
    except PikeException as exc:
        # Embeddings are produced by Azure OpenAI; if the integration is missing
        # or the provider rejects the request, degrade gracefully to an empty
        # result + note (the agent is told to say it lacks the info) rather than
        # surfacing a raw provider/config error to the end user.
        if str(exc.code).startswith("EMBEDDINGS"):
            return {
                "query": query,
                "results": [],
                "note": f"Knowledge base search is unavailable: {exc.message}",
            }
        raise
    return {
        "query": query,
        "results": [
            {
                "content": r["content"],
                "score": round(r["score"], 4),
                "source_title": r["source_title"],
                "document_id": r["document_id"],
                "chunk_index": r.get("chunk_index", 0),
                "metadata": r.get("metadata"),
            }
            for r in results
        ],
    }
