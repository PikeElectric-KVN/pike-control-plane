"""An Anthropic-shaped client for Azure AI Foundry.

`AzureFoundryClient` exposes exactly the slice of `anthropic.AsyncAnthropic`
this repo uses, so every existing call site keeps its request/response code:

    client.messages.create(**kwargs)              → await → Anthropic-shaped Message
    client.messages.stream(**kwargs)              → async with → events + get_final_message()
    client.beta.messages.create(betas=[...], ...) → same, `betas` dropped
    client.beta.messages.stream(betas=[...], ...) → same, `betas` dropped
    client.beta.files.upload(...)                 → raises (no Azure equivalent)

Azure routes by *deployment*: the `model=` kwarg carries the deployment name,
the same convention `embedding_service.py` already documents. Callers get that
name from `LLM.model_for()`, so nothing here maps model ids.
"""
from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import openai
from openai import AsyncAzureOpenAI, AsyncOpenAI

from app.core.errors import PikeException
from app.core.logger import get_logger
from app.llm import translate

logger = get_logger(__name__)

# Kwargs `_build_payload` handles explicitly (translated, or dropped because
# they only mean something to Anthropic). Anything else is logged and ignored
# rather than forwarded, which would 400 the request.
_CONSUMED = ("betas", "mcp_servers", "system", "tools", "tool_choice",
             "messages", "model", "max_tokens", "stop_sequences", "metadata")

# Sampling kwargs that mean the same thing on both APIs.
_PASS_THROUGH = ("temperature", "top_p", "seed", "user")

# The `/models` fallback route versions independently of `/openai/deployments`:
# its versions are preview-shaped, while the App Settings field is documented
# with (and placeholdered as) an Azure OpenAI version like `2024-02-01`, which
# `/models` rejects. So reuse what the user typed only when it looks like a
# Model Inference version, and otherwise substitute one.
_INFERENCE_API_VERSION = "2024-05-01-preview"


class AzureFoundryClient:
    def __init__(self, *, api_key: str, endpoint: str, api_version: str) -> None:
        base = endpoint.rstrip("/")
        self._raw = AsyncAzureOpenAI(
            api_key=api_key,
            azure_endpoint=base,
            api_version=api_version,
            timeout=600.0,          # App Builder turns can run long
            max_retries=2,
        )
        # Second route, same resource. An AI Foundry resource serves OpenAI
        # deployments under `/openai/deployments/{name}/`, but a deployment of
        # any other model family (Llama, Mistral, DeepSeek, Grok, Phi, Cohere)
        # exists *only* under the provider-neutral Model Inference route at
        # `/models`, with the deployment passed as `model` in the body. Ask the
        # wrong one and it answers `DeploymentNotFound` — byte-identical to a
        # genuinely mistyped name. `_request` falls back rather than making the
        # user know which family their deployment belongs to.
        inference_version = (
            api_version if "preview" in api_version.lower() else _INFERENCE_API_VERSION
        )
        self._inference = AsyncOpenAI(
            api_key=api_key,
            base_url=f"{base}/models",
            default_query={"api-version": inference_version},
            default_headers={"api-key": api_key},   # /models takes either this or Bearer
            timeout=600.0,
            max_retries=2,
        )
        self.messages = _Messages(self._raw, self._inference)
        # `beta.messages` is the same surface — the beta endpoint exists on
        # Anthropic only to gate Files API / PDF / MCP features.
        self.beta = SimpleNamespace(messages=self.messages, files=_Files())


class _Files:
    async def upload(self, **_kwargs: Any) -> Any:
        raise PikeException(
            code="AI_PROVIDER_UNSUPPORTED",
            message=(
                "Azure AI Foundry has no Files API — attachments larger than 5 MB are "
                "only supported on the Anthropic provider. Attach a smaller file."
            ),
            status_code=422,
        )


class _Messages:
    def __init__(self, raw: AsyncAzureOpenAI, inference: AsyncOpenAI) -> None:
        self._raw = raw
        self._inference = inference

    async def create(self, **kwargs: Any) -> translate.Message:
        payload = _build_payload(kwargs)
        _, completion = await _request(self._raw, payload, self._inference)
        return translate.from_openai_completion(completion)

    def stream(self, **kwargs: Any) -> "_MessageStream":
        """Synchronous by design — mirrors the Anthropic SDK, where
        `messages.stream(...)` returns an async context manager."""
        return _MessageStream(self._raw, _build_payload(kwargs, stream=True), self._inference)


class _MessageStream:
    def __init__(
        self, raw: AsyncAzureOpenAI, payload: dict[str, Any], inference: AsyncOpenAI,
    ) -> None:
        self._raw = raw
        self._inference = inference
        self._used: Any = raw       # whichever route actually answered
        self._payload = payload
        self._stream: Any = None
        self._acc = translate.StreamAccumulator()

    async def __aenter__(self) -> "_MessageStream":
        self._used, self._stream = await _request(self._raw, self._payload, self._inference)
        return self

    async def __aexit__(self, *_exc: Any) -> bool:
        if self._stream is not None:
            try:
                await self._stream.close()
            except Exception:  # noqa: BLE001 — closing a finished stream must never mask the real error
                pass
        return False

    def __aiter__(self) -> Any:
        return self._iterate()

    async def _iterate(self) -> Any:
        try:
            async for chunk in self._stream:
                for event in self._acc.add_chunk(chunk):
                    yield event
        except openai.OpenAIError as exc:
            raise _provider_error(exc, self._used, self._payload) from exc

    @property
    def text_stream(self) -> Any:
        """Text deltas only — the SDK helper `custom_page_service` streams on."""
        return self._text_stream()

    async def _text_stream(self) -> Any:
        async for event in self._iterate():
            if event.type == "content_block_delta" and getattr(event.delta, "type", None) == "text_delta":
                yield event.delta.text

    async def get_final_message(self) -> translate.Message:
        return self._acc.final_message()


# ── Request assembly ───────────────────────────────────────────────────────

def _build_payload(kwargs: dict[str, Any], *, stream: bool = False) -> dict[str, Any]:
    if kwargs.pop("mcp_servers", None):
        logger.warning(
            "azure_client: dropping mcp_servers — the remote MCP connector is Anthropic-only"
        )
    kwargs.pop("betas", None)

    payload: dict[str, Any] = {
        "model": kwargs.get("model"),
        "messages": translate.to_openai_messages(
            kwargs.get("messages") or [], kwargs.get("system"),
        ),
    }

    max_tokens = kwargs.get("max_tokens")
    if max_tokens and max_tokens > 0:
        payload["max_tokens"] = max_tokens

    tools = translate.to_openai_tools(kwargs.get("tools"))
    if tools:
        payload["tools"] = tools
        choice = translate.to_openai_tool_choice(kwargs.get("tool_choice"))
        if choice is not None:
            payload["tool_choice"] = choice

    stop = kwargs.get("stop_sequences")
    if stop:
        payload["stop"] = stop

    for key in _PASS_THROUGH:
        if kwargs.get(key) is not None:
            payload[key] = kwargs[key]

    for key in kwargs:
        if key not in _CONSUMED and key not in _PASS_THROUGH:
            logger.warning("azure_client: ignoring unsupported kwarg", kwarg=key)

    if stream:
        payload["stream"] = True
        # Without this the stream carries no token counts at all, and the App
        # Builder's counter would never reconcile off its char estimate.
        payload["stream_options"] = {"include_usage": True}

    return payload


async def _attempt(client: Any, payload: dict[str, Any]) -> Any:
    try:
        return await client.chat.completions.create(**payload)
    except openai.BadRequestError as exc:
        # Newer Azure deployments (o-series / GPT-5 class) reject `max_tokens`
        # and demand `max_completion_tokens`. The api-version the user picked
        # decides which is valid, so retry once on that exact complaint rather
        # than guessing up front.
        if "max_completion_tokens" in str(exc) and "max_tokens" in payload:
            retried = dict(payload)
            retried["max_completion_tokens"] = retried.pop("max_tokens")
            return await client.chat.completions.create(**retried)
        raise


async def _request(
    raw: AsyncAzureOpenAI, payload: dict[str, Any], inference: AsyncOpenAI | None = None,
) -> tuple[Any, Any]:
    """Send the request; return `(client that answered, result)`.

    Tries the Azure OpenAI deployment route first and falls back to Foundry's
    `/models` Model Inference route on a 404 — see `AzureFoundryClient` for why
    both exist. Only 404 falls back: a 401 means the key is wrong on *both*
    routes, and re-sending a long App Builder turn to be rejected twice would
    just double the user's wait.
    """
    try:
        return raw, await _attempt(raw, payload)
    except openai.OpenAIError as exc:
        if inference is None or getattr(exc, "status_code", None) != 404:
            raise _provider_error(exc, raw, payload) from exc
        primary = exc
        logger.info(
            "azure_client: deployment route 404'd, retrying on the /models route",
            deployment=payload.get("model"),
        )
    try:
        return inference, await _attempt(inference, payload)
    except openai.OpenAIError as exc:
        # Not every resource exposes `/models` — one that doesn't answers
        # `api_not_supported` without ever looking at the deployment name. Only
        # a second `DeploymentNotFound` means the fallback genuinely ruled the
        # name out; anything else and the deployment-route error is still the
        # real diagnosis, so report that instead of sending the user chasing a
        # route their resource doesn't have.
        if "DeploymentNotFound" not in str(exc):
            raise _provider_error(primary, raw, payload) from primary
        raise _provider_error(exc, inference, payload, tried_both=True) from exc


def _provider_error(
    exc: Exception,
    raw: Any = None,
    payload: dict[str, Any] | None = None,
    *,
    tried_both: bool = False,
) -> PikeException:
    """Turn an SDK error into the readable, typed shape the UI already renders.

    Mirrors `EmbeddingService`'s `EMBEDDINGS_FAILED` (502) treatment of a failed
    Azure call — a 401 from a bad key must read as a configuration problem, not
    as a stack trace in the chat transcript.

    Config errors name the deployment and URL that were actually tried. Azure's
    own 404 body says only "the deployment does not exist", which is useless
    when an app has two deployments configured (`deployment` for the smart tier,
    `deployment_fast` for helper calls) and only one of them is wrong — and
    equally useless when the endpoint itself is the mistake. Neither value is a
    secret; both are typed in plainly under App Settings.
    """
    status = getattr(exc, "status_code", None)
    detail = str(exc)[:400]
    deployment = str((payload or {}).get("model") or "") or "(none)"
    base = str(getattr(raw, "base_url", "") or "").rstrip("/")
    if status in (401, 403):
        return PikeException(
            code="AI_PROVIDER_AUTH_FAILED",
            message=(
                "Azure AI Foundry rejected the API key for this app. Check the key and "
                f"endpoint under App Settings → Integrations → AI Provider. ({detail})"
            ),
            status_code=502,
        )
    if status == 404:
        where = f" at {base}" if base else ""
        routes = (
            " Both the /openai/deployments and /models routes were tried, so the name or "
            "the endpoint is wrong — not the model family."
            if tried_both else ""
        )
        return PikeException(
            code="AI_PROVIDER_MISCONFIGURED",
            message=(
                f'Azure AI Foundry has no deployment named "{deployment}"{where}.{routes} '
                "Check the deployment name, endpoint and API version under "
                f"App Settings → Integrations → AI Provider. ({detail})"
            ),
            status_code=502,
        )
    return PikeException(
        code="AI_PROVIDER_ERROR",
        message=f"Azure AI Foundry request failed: {detail}",
        status_code=502,
    )
