"""Per-app LLM provider resolution.

One seam that every AI feature goes through. The provider is chosen **per app**
from the `anthropic` integration's metadata — the toggle App Settings →
Integrations → AI Provider has always written (`{"provider": "anthropic"}` or
`{"provider": "azure", "endpoint": …, "deployment": …, "api_version": …}`); this
module is what finally reads it.

Adding a third provider means adding a branch here plus a client module — not
touching the ~16 call sites again.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

from app.core.errors import PikeException
from app.models.app_integration import ANTHROPIC
from app.services.integration_service import IntegrationService

# Model tiers. "fast" is the small/cheap model behind formulas, SQL, titles and
# voice parsing; "smart" is the build-quality model behind page/section
# generation. Previously pasted as literals at ~10 call sites.
ANTHROPIC_FAST = "claude-haiku-4-5-20251001"
ANTHROPIC_SMART = "claude-sonnet-5-5"

FAST = "fast"
SMART = "smart"

# Provider names. A Foundry resource serves Claude deployments and OpenAI-family
# deployments on *different routes with different wire protocols*, so they are
# two providers here even though the user configures one integration:
#
#   azure_anthropic  {endpoint}/anthropic/v1/messages     Claude Messages API
#   azure            {endpoint}/openai/deployments/{d}/…  OpenAI chat completions
#
# The first needs no translation at all — it is the same API every call site in
# this repo already speaks. Only the second goes through `azure_client`.
P_ANTHROPIC = "anthropic"
P_AZURE = "azure"
P_AZURE_ANTHROPIC = "azure_anthropic"


def response_text(message: Any) -> str:
    """All text in a response, in order. Newer Claude models emit thinking
    blocks (which have no `.text`) before the text by default, so callers must
    never index `content[0]` directly."""
    return "".join(
        getattr(b, "text", "") or ""
        for b in (getattr(message, "content", None) or [])
        if getattr(b, "type", None) == "text"
    )


@dataclass
class LLM:
    """A resolved provider: the client to call, plus what it can and can't do."""
    name: str                        # "anthropic" | "azure" | "azure_anthropic"
    client: Any                      # AsyncAnthropic(Foundry), or AzureFoundryClient
    deployment: str | None = None    # azure only
    fast_deployment: str | None = None
    # Every deployment configured on the integration (main, fast, extras) —
    # the names an agent or workflow step may pick on Foundry.
    deployments: tuple[str, ...] = ()

    @property
    def is_azure(self) -> bool:
        """Routed by deployment name rather than model id — true for both
        Foundry flavours, which is what `model_for` keys off."""
        return self.name.startswith("azure")

    @property
    def speaks_anthropic(self) -> bool:
        """Talks the Messages API natively, so no `azure_client` translation."""
        return self.name in (P_ANTHROPIC, P_AZURE_ANTHROPIC)

    @property
    def supports_files_api(self) -> bool:
        """Anthropic's Files API — the >5 MB attachment path. Not offered by
        Foundry, on either route."""
        return self.name == P_ANTHROPIC

    @property
    def supports_pdf(self) -> bool:
        """Native PDF `document` blocks. Azure *chat* deployments have none;
        Claude on Foundry is the real Messages API and does."""
        return self.speaks_anthropic

    @property
    def supports_mcp(self) -> bool:
        """Anthropic's server-side remote-MCP connector."""
        return self.speaks_anthropic

    @property
    def label(self) -> str:
        return "Azure AI Foundry" if self.is_azure else "Anthropic"

    def model_for(
        self, tier: str = FAST, requested: str | None = None, override: str | None = None,
    ) -> str:
        """The model id to send.

        `override` is an explicit, provider-aware user choice — the App Builder's
        per-app model — and wins everywhere.

        `requested` is an agent's or workflow step's configured model. On
        Anthropic it is sent as-is. On Foundry requests route by *deployment*,
        so it is used when it names one of the integration's configured
        deployments (which is what the model pickers offer there) and otherwise
        falls back to the app's default deployment — a Claude model id saved
        before the app moved to Foundry must not 404 every call.
        """
        if override:
            return override
        if self.is_azure:
            if requested and requested in self.deployments:
                return requested
            if tier == FAST and self.fast_deployment:
                return self.fast_deployment
            return self.deployment or ""
        if requested:
            return requested
        return ANTHROPIC_SMART if tier == SMART else ANTHROPIC_FAST


async def resolve_llm(
    db,
    app_id: str,
    *,
    code: str = "AI_NOT_CONFIGURED",
    status_code: int = 503,
) -> LLM:
    """Resolve this app's LLM provider, or raise.

    `code`/`status_code` keep each call site's existing error contract intact
    (the agent loop and custom pages raise `ANTHROPIC_NOT_CONFIGURED`/500; the
    rest raise `AI_NOT_CONFIGURED`/503).
    """
    integration = await IntegrationService(db).get_integration(app_id, ANTHROPIC)
    if not integration or not integration.key:
        raise PikeException(
            code=code,
            message="AI provider is not configured for this app.",
            status_code=status_code,
        )

    metadata = integration.metadata or {}
    provider = str(metadata.get("provider") or "anthropic").lower()

    if provider in (P_AZURE, P_AZURE_ANTHROPIC):
        endpoint = str(metadata.get("endpoint") or "").strip()
        deployment = str(metadata.get("deployment") or "").strip()
        api_version = str(metadata.get("api_version") or "").strip()
        fast_deployment = str(metadata.get("deployment_fast") or "").strip() or None
        flavor = _foundry_flavor(metadata, deployment)

        required = [("endpoint", endpoint), ("deployment", deployment)]
        # The Claude route carries its version in the `anthropic-version` header
        # the SDK sets itself — there is no api-version query param to supply,
        # so demanding one would block a correctly configured Claude deployment.
        if flavor == P_AZURE:
            required.append(("API version", api_version))
        missing = [label for label, value in required if not value]
        if missing:
            raise PikeException(
                code="AI_PROVIDER_MISCONFIGURED",
                message=(
                    "The Azure AI Foundry provider is missing " + ", ".join(missing) + ". "
                    "Complete it under App Settings → Integrations → AI Provider."
                ),
                status_code=400,
            )

        deployments = configured_deployments(metadata)
        if flavor == P_AZURE_ANTHROPIC:
            return LLM(
                name=P_AZURE_ANTHROPIC,
                client=_foundry_anthropic_client(integration.key, endpoint),
                deployment=deployment,
                fast_deployment=fast_deployment,
                deployments=deployments,
            )

        from app.llm.azure_client import AzureFoundryClient
        return LLM(
            name=P_AZURE,
            client=AzureFoundryClient(
                api_key=integration.key, endpoint=endpoint, api_version=api_version,
            ),
            deployment=deployment,
            fast_deployment=fast_deployment,
            deployments=deployments,
        )

    import anthropic
    return LLM(
        name=P_ANTHROPIC,
        client=anthropic.AsyncAnthropic(
            api_key=integration.key, timeout=600.0, max_retries=2,
        ),
    )


def configured_deployments(metadata: dict) -> tuple[str, ...]:
    """The Foundry deployments an app has configured, main one first: the
    deployment, the fast one, then any extras. Foundry has no API that reliably
    lists a resource's deployments, so these are the names to offer."""
    names = [metadata.get("deployment"), metadata.get("deployment_fast")]
    names += list(metadata.get("deployments") or [])
    return tuple(dict.fromkeys(str(n).strip() for n in names if str(n or "").strip()))


def _foundry_flavor(metadata: dict, deployment: str) -> str:
    """Which Foundry route this deployment lives on.

    `provider: "azure_anthropic"` states it outright. Older integrations saved
    before the Claude route existed only say `"azure"`, so fall back to the
    deployment name: Foundry defaults a deployment's name to the model id, so
    anything starting `claude` is a Claude deployment. A custom name defeats
    that, which is why the explicit provider value exists — re-save the
    integration and the guess stops mattering.
    """
    declared = str(metadata.get("provider") or "").strip().lower()
    if declared == P_AZURE_ANTHROPIC:
        return P_AZURE_ANTHROPIC
    return P_AZURE_ANTHROPIC if deployment.lower().startswith("claude") else P_AZURE


def _foundry_anthropic_client(api_key: str, endpoint: str) -> Any:
    """A Claude-on-Foundry client, talking `{endpoint}/anthropic/v1/messages`.

    No `azure_client` facade and no `translate` layer: this is the Messages API
    that every call site in this repo is already written against.
    """
    import anthropic

    host = urlparse(endpoint if "://" in endpoint else f"https://{endpoint}").hostname or ""
    if ".services.ai.azure." in host:
        # Pass `resource`, not `base_url`. `AnthropicFoundry` reads
        # $ANTHROPIC_FOUNDRY_RESOURCE whenever `resource` is None and then
        # rejects the pair as mutually exclusive — so a stray env var on the
        # host would break every request. An explicit resource pre-empts it.
        return anthropic.AsyncAnthropicFoundry(
            api_key=api_key, resource=host.split(".")[0], timeout=600.0, max_retries=2,
        )
    # Private endpoint or sovereign cloud: the resource name can't be recovered
    # from the host, and `base_url` would hit the env-var collision above. The
    # plain client takes an explicit base_url and consults no environment.
    return anthropic.AsyncAnthropic(
        api_key=api_key, base_url=f"{endpoint.rstrip('/')}/anthropic",
        timeout=600.0, max_retries=2,
    )
