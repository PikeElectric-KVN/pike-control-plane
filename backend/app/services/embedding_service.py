"""Text embeddings for the Knowledge Base (RAG) via Azure OpenAI (Azure AI Foundry).

Anthropic has no embeddings API, so embeddings come from a separate provider —
here, an Azure OpenAI embeddings *deployment*. The credentials are resolved
per-app from AppIntegration (type "azure_openai"), falling back to platform-wide
settings for dev / single-tenant deploys. Called over httpx — no provider SDK
needed. Azure authenticates with an `api-key` header (not Bearer) and routes by
deployment name in the URL path:

    {endpoint}/openai/deployments/{deployment}/embeddings?api-version={version}
"""
from __future__ import annotations

from dataclasses import dataclass

import httpx

from app.core.config import settings
from app.core.errors import PikeException
from app.models.app_integration import AZURE_OPENAI
from app.models.kb_chunk import EMBEDDING_DIM
from app.services.integration_service import IntegrationService

_BATCH = 128  # inputs per request


@dataclass
class _AzureConfig:
    api_key: str
    endpoint: str       # base resource URL, e.g. https://my-res.openai.azure.com
    deployment: str     # the embeddings deployment name (EMBEDDING_MODEL)
    api_version: str

    def embeddings_url(self) -> str:
        base = self.endpoint.rstrip("/")
        return f"{base}/openai/deployments/{self.deployment}/embeddings?api-version={self.api_version}"


class EmbeddingService:
    def __init__(self, db):
        self.db = db

    async def _resolve_config(self, app_id: str) -> _AzureConfig:
        """Resolve Azure OpenAI credentials for this app, then fall back to the
        platform-wide settings. A partial config (any required piece missing) is
        treated as 'not configured'."""
        integration = await IntegrationService(self.db).get_integration(app_id, AZURE_OPENAI)
        if integration and integration.key:
            md = integration.metadata or {}
            cfg = _AzureConfig(
                api_key=integration.key,
                endpoint=str(md.get("endpoint") or ""),
                deployment=str(md.get("embedding_model") or ""),
                api_version=str(md.get("api_version") or ""),
            )
            if cfg.endpoint and cfg.deployment and cfg.api_version:
                return cfg

        # Platform fallback (dev / single-tenant).
        cfg = _AzureConfig(
            api_key=settings.AZURE_OPENAI_API_KEY,
            endpoint=settings.AZURE_OPENAI_ENDPOINT,
            deployment=settings.EMBEDDING_MODEL,
            api_version=settings.AZURE_OPENAI_API_VERSION,
        )
        if cfg.api_key and cfg.endpoint and cfg.deployment and cfg.api_version:
            return cfg

        raise PikeException(
            code="EMBEDDINGS_NOT_CONFIGURED",
            message=(
                "Azure OpenAI embeddings are not configured for this app. Add an "
                "'Azure OpenAI (embeddings)' integration with an API key, endpoint, "
                "embedding model (deployment), and API version — or set the platform "
                "AZURE_OPENAI_* fallback."
            ),
            status_code=400,
        )

    async def embed_texts(self, app_id: str, texts: list[str], model: str | None = None) -> list[list[float]]:
        """Embed a list of texts, preserving order. Batches large inputs. The
        Azure deployment is taken from the resolved config; `model` is accepted
        for call-site compatibility but ignored (Azure routes by deployment)."""
        if not texts:
            return []
        cfg = await self._resolve_config(app_id)
        out: list[list[float]] = []
        async with httpx.AsyncClient(timeout=60) as client:
            for i in range(0, len(texts), _BATCH):
                batch = texts[i:i + _BATCH]
                resp = await client.post(
                    cfg.embeddings_url(),
                    headers={"api-key": cfg.api_key},
                    json={"input": batch},
                )
                if resp.status_code != 200:
                    raise PikeException(
                        code="EMBEDDINGS_FAILED",
                        message=f"Azure OpenAI embeddings error ({resp.status_code}): {resp.text[:300]}",
                        status_code=502,
                    )
                data = resp.json().get("data", [])
                data.sort(key=lambda d: d["index"])  # ensure input order
                out.extend(d["embedding"] for d in data)
        if out and len(out[0]) != EMBEDDING_DIM:
            raise PikeException(
                code="EMBEDDINGS_DIM_MISMATCH",
                message=f"Embedding model returned dim {len(out[0])}, expected {EMBEDDING_DIM}.",
                status_code=502,
            )
        return out

    async def embed_query(self, app_id: str, text: str, model: str | None = None) -> list[float]:
        vecs = await self.embed_texts(app_id, [text], model=model)
        return vecs[0] if vecs else []
