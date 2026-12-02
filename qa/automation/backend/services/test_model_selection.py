"""Which model a call sends — `LLM.model_for`, pure, no provider calls.

The agent's own model (Agent settings / workflow step) must take effect on
Azure AI Foundry when it names a configured deployment — it used to be ignored
there, so every agent ran on the app's default deployment.
"""
from __future__ import annotations

from app.llm.provider import (
    ANTHROPIC_FAST, ANTHROPIC_SMART, FAST, LLM, SMART, configured_deployments,
)


def _foundry() -> LLM:
    return LLM(name="azure_anthropic", client=None, deployment="claude-main",
               fast_deployment="claude-fast", deployments=("claude-main", "claude-fast", "claude-big"))


def test_on_foundry_an_agents_configured_deployment_is_used():
    assert _foundry().model_for(SMART, requested="claude-big") == "claude-big"
    assert _foundry().model_for(FAST, requested="claude-big") == "claude-big"


def test_on_foundry_an_unknown_model_falls_back_to_the_tier_default():
    # e.g. a Claude model id saved before the app moved to Foundry
    assert _foundry().model_for(SMART, requested="claude-sonnet-4-6") == "claude-main"
    assert _foundry().model_for(FAST, requested="claude-sonnet-4-6") == "claude-fast"


def test_app_default_means_no_requested_model():
    assert _foundry().model_for(SMART, requested="") == "claude-main"
    anthropic = LLM(name="anthropic", client=None)
    assert anthropic.model_for(SMART, requested="") == ANTHROPIC_SMART
    assert anthropic.model_for(FAST) == ANTHROPIC_FAST


def test_on_anthropic_the_agents_model_is_sent_as_is():
    assert LLM(name="anthropic", client=None).model_for(SMART, requested="claude-opus-5-5") == "claude-opus-5-5"


def test_the_app_builders_choice_wins_everywhere():
    assert _foundry().model_for(SMART, requested="claude-big", override="claude-fast") == "claude-fast"


def test_configured_deployments_are_ordered_and_deduped():
    md = {"deployment": "a", "deployment_fast": "b", "deployments": ["c", "a", " ", "d"]}
    assert configured_deployments(md) == ("a", "b", "c", "d")


# ── Through the agent request builder (chat AND workflow "run a saved agent") ──
#
# A workflow step that calls a saved agent goes through AgentLoopService.run →
# _build_request_kwargs, the same as the agent chat, so these cover both.

from types import SimpleNamespace

from app.services.agent_loop_service import AgentLoopService


def _request_model(agent, builder_model=None):
    prepared = SimpleNamespace(
        llm=_foundry(), sys_prompt="x", anthropic_tools=[], mcp_servers=[],
        attachment_betas=[], builder_model=builder_model,
    )
    kwargs, _ = AgentLoopService(None)._build_request_kwargs(prepared, [], agent)  # type: ignore[arg-type]
    return kwargs["model"]


def test_a_saved_agents_model_is_what_the_request_sends():
    agent = SimpleNamespace(id="a", model="claude-big", max_tokens=0, is_system=False)
    assert _request_model(agent) == "claude-big"


def test_an_agent_on_app_default_sends_the_default_deployment():
    agent = SimpleNamespace(id="a", model="", max_tokens=0, is_system=False)
    assert _request_model(agent) == "claude-main"


def test_the_app_builders_seeded_model_never_shadows_the_default():
    builder = SimpleNamespace(id="b", model="claude-big", max_tokens=0, is_system=True)
    assert _request_model(builder) == "claude-main"
    assert _request_model(builder, builder_model="claude-fast") == "claude-fast"
