from __future__ import annotations

from typing import TypeVar

from pydantic import BaseModel, EmailStr, Field, model_validator
from pydantic import ValidationError as PydanticValidationError

from app.core.errors import ValidationError


class SendgridMetadata(BaseModel):
    sender_email: EmailStr
    sender_name: str = Field(min_length=1, max_length=255)


class AnthropicMetadata(BaseModel):
    # 'azure_anthropic' is a Claude deployment on a Foundry resource, served by
    # the Messages API at {endpoint}/anthropic; 'azure' is an OpenAI-family
    # deployment on the chat-completions route. Different wire protocols, so
    # they resolve to different clients — see `app.llm.provider`.
    provider: str = Field(default="anthropic", pattern=r"^(anthropic|azure|azure_anthropic)$")
    # Azure AI Foundry inference fields — required on both azure providers
    endpoint: str | None = Field(default=None, max_length=512)
    deployment: str | None = Field(default=None, max_length=255)
    api_version: str | None = Field(default=None, max_length=64)
    # Optional cheaper deployment for the "fast" tier (formulas, SQL, titles,
    # voice parsing). Falls back to `deployment` when unset — see
    # `app.llm.provider.LLM.model_for`.
    deployment_fast: str | None = Field(default=None, max_length=255)
    # Extra deployment names on the same resource, offered in the App Builder's
    # model picker. Foundry exposes no API that reliably lists a resource's
    # deployments, so the choices have to be declared here — see
    # `app.llm.builder_model.choices_for`.
    deployments: list[str] | None = Field(default=None, max_length=20)

    @model_validator(mode="after")
    def _azure_fields_required(self) -> "AnthropicMetadata":
        if self.provider.startswith("azure"):
            required = ["endpoint", "deployment"]
            # The Claude route versions via the `anthropic-version` header the
            # SDK sends; there is no api-version query param to supply.
            if self.provider == "azure":
                required.append("api_version")
            missing = [f for f in required if not getattr(self, f)]
            if missing:
                raise ValueError(f"Azure provider requires: {', '.join(missing)}")
        return self


class AzureOpenAIMetadata(BaseModel):
    """Non-secret config for the Azure OpenAI (embeddings) integration. The
    secret API key is stored separately as the encrypted `value`."""
    endpoint: str = Field(min_length=1, max_length=512)          # AZURE_OPENAI_ENDPOINT
    embedding_model: str = Field(min_length=1, max_length=255)   # EMBEDDING_MODEL (deployment name)
    api_version: str = Field(min_length=1, max_length=64)        # AZURE_OPENAI_API_VERSION
    document_intelligence: bool = False
    document_intelligence_endpoint: str | None = Field(default=None, max_length=512)


class AzureBlobMetadata(BaseModel):
    container: str = Field(min_length=1, max_length=255)


class MapsMetadata(BaseModel):
    """Basemap config, as written by `PUT /apps/{id}/map-tiles/settings`.

    `maps` is in `SUPPORTED_TYPES`, so the generic integrations route accepts
    the type and has to validate it too — otherwise it falls through to
    `AnthropicMetadata` and either 500s on a real basemap config or, worse,
    quietly overwrites the app's provider with `anthropic`, which
    `tiles.get_provider` does not know and silently resolves to the default.
    """
    provider: str = Field(min_length=1)
    light_url: str | None = Field(default=None, max_length=512)
    dark_url: str | None = Field(default=None, max_length=512)
    attribution: str | None = Field(default=None, max_length=512)

    @model_validator(mode="after")
    def _known_provider(self) -> "MapsMetadata":
        # Imported here rather than at module scope: the provider registry lives
        # in the service layer, and schemas are imported by it.
        from app.services.map_tile_service import get_provider

        if get_provider(self.provider).id != self.provider:
            raise ValueError(f"Unknown basemap provider: {self.provider}")
        if self.provider == "custom" and not (self.light_url or "").strip():
            raise ValueError("A custom provider needs at least a light tile URL")
        return self


_Metadata = TypeVar("_Metadata", bound=BaseModel)


def coerce_metadata(model: type[_Metadata], metadata: dict) -> dict:
    """Validate an integration's metadata blob, as the application's error.

    Constructing the model directly raises `pydantic.ValidationError`, which is
    neither `app.core.errors.ValidationError` nor FastAPI's
    `RequestValidationError` — no handler claims it, so ordinary bad input
    reaches `unhandled_exception_handler` and is served as a 500. Both
    integration routers call this instead so a typo'd field is a 422 that names
    the field, as the hand-written missing-metadata checks beside it already are.
    """
    try:
        return model(**metadata).model_dump()
    except PydanticValidationError as exc:
        field_errors = {
            ".".join(str(p) for p in err["loc"]) or "metadata": err["msg"]
            for err in exc.errors()
        }
        detail = "; ".join(f"{field}: {msg}" for field, msg in field_errors.items())
        raise ValidationError(f"Invalid metadata — {detail}", field_errors=field_errors) from exc


class IntegrationUpsert(BaseModel):
    value: str = Field(min_length=1)
    metadata: dict | None = None


class IntegrationResponse(BaseModel):
    integration_type: str
    configured: bool
    metadata: dict | None
    created_at: str | None
    updated_at: str | None
