"""The generator must refuse to hand back output the model never finished.

`parse_sections` tolerates partial output on purpose — the live preview renders
whatever has streamed so far. The danger is the *save*: a page cut off
mid-statement is a SyntaxError, so the browser runs none of the script and the
page renders as a dead skeleton with nothing in the console tying it back to
generation. Worse, refining it regenerates into the same ceiling, so the AI
builder can never recover on its own. These tests pin the guard that turns that
silent corruption into a loud failure, for both the buffered and streamed paths:

  • stop_reason "max_tokens" → GENERATION_TRUNCATED, nothing returned to persist
  • a clean stop → the text comes back untouched
  • the stream still yields every delta it received before raising, so the user
    keeps the preview they watched being written
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.core.errors import PikeException
from app.services import custom_page_service as cps


# ── Fakes shaped like the Anthropic SDK's message + stream objects ─────────

def _message(text: str, stop_reason: str):
    return SimpleNamespace(
        stop_reason=stop_reason,
        content=[SimpleNamespace(type="text", text=text)],
    )


class _FakeStream:
    def __init__(self, deltas: list[str], stop_reason: str):
        self._deltas, self._stop_reason = deltas, stop_reason

    @property
    def text_stream(self):
        async def gen():
            for delta in self._deltas:
                yield delta
        return gen()

    async def get_final_message(self):
        return _message("".join(self._deltas), self._stop_reason)


class _FakeStreamCM:
    def __init__(self, stream: _FakeStream):
        self._stream = stream

    async def __aenter__(self):
        return self._stream

    async def __aexit__(self, *_exc):
        return False


def _service(monkeypatch, *, deltas=(), stop_reason="end_turn"):
    """A CustomPageService whose only live code is the path under test: the
    prompt build and the attachment pipeline are stubbed, so no db and no
    network are involved."""
    stream = _FakeStream(list(deltas), stop_reason)
    client = SimpleNamespace(
        messages=SimpleNamespace(
            stream=lambda **_kw: _FakeStreamCM(stream),
            create=_make_create(stream),
        ),
    )
    llm = SimpleNamespace(client=client, name="Anthropic", model_for=lambda *_a, **_k: "fake-model")

    svc = cps.CustomPageService(db=None)

    async def _prepare(**_kwargs):
        return llm, "system", "user"

    async def _content(*_args, **_kwargs):
        return "user", None

    monkeypatch.setattr(svc, "_prepare", _prepare)
    monkeypatch.setattr(cps, "build_content_with_attachments", _content)
    return svc


def _make_create(stream: _FakeStream):
    async def create(**_kwargs):
        return await stream.get_final_message()
    return create


# ── Streamed path ──────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_stream_generate_raises_when_cut_off_at_the_token_cap(monkeypatch):
    svc = _service(monkeypatch, deltas=["<<<PIKE:JS>>>", "if (document.ready"],
                   stop_reason="max_tokens")

    seen: list[str] = []
    with pytest.raises(PikeException) as exc:
        async for delta in svc.stream_generate(
            app_id="app-1", actor_id="user-1", prompt="build it", variant="section",
        ):
            seen.append(delta)

    assert exc.value.code == "GENERATION_TRUNCATED"
    # The preview the user watched is still delivered in full — it's only the
    # save that's unsafe, and the raise lands after the last delta.
    assert seen == ["<<<PIKE:JS>>>", "if (document.ready"]


@pytest.mark.asyncio
async def test_stream_generate_passes_a_complete_response_through(monkeypatch):
    svc = _service(monkeypatch, deltas=["<<<PIKE:HTML>>>", "<div></div>"],
                   stop_reason="end_turn")

    seen = [delta async for delta in svc.stream_generate(
        app_id="app-1", actor_id="user-1", prompt="build it", variant="section",
    )]

    assert seen == ["<<<PIKE:HTML>>>", "<div></div>"]


# ── Buffered path (the AI builder's create_section/create_page tools) ──────

@pytest.mark.asyncio
async def test_buffered_generate_raises_rather_than_returning_half_a_page(monkeypatch):
    svc = _service(monkeypatch, deltas=["<<<PIKE:JS>>>", "function init("],
                   stop_reason="max_tokens")

    with pytest.raises(PikeException) as exc:
        await svc.generate(app_id="app-1", actor_id="user-1", prompt="build it",
                           variant="section")

    assert exc.value.code == "GENERATION_TRUNCATED"


@pytest.mark.asyncio
async def test_buffered_generate_returns_sections_when_the_model_finished(monkeypatch):
    svc = _service(
        monkeypatch,
        deltas=[f"{cps.M_HTML}\n<div id=root></div>\n{cps.M_CSS}\n#root{{}}\n{cps.M_JS}\ninit();"],
        stop_reason="end_turn",
    )

    content = await svc.generate(app_id="app-1", actor_id="user-1", prompt="build it",
                                 variant="section")

    assert content["html"] == "<div id=root></div>"
    assert content["js"] == "init();"


# ── The cap itself ─────────────────────────────────────────────────────────

def test_output_cap_matches_the_app_builder_agent():
    """A page's whole HTML+CSS+JS has to land in one reply — there is no
    continuation turn — so this generator needs the same headroom the builder
    agent was already given after it shipped half-built apps at 8192."""
    from app.system_tools.builder_tool_seeds import SYSTEM_APP_BUILDER_AGENT_MAX_TOKENS

    assert cps.MAX_TOKENS == SYSTEM_APP_BUILDER_AGENT_MAX_TOKENS
