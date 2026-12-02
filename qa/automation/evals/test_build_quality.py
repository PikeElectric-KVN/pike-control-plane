"""Does the App Builder still build good apps?

Two tests per brief in `briefs/`. Each runs the real agent — the real system
prompt, the real 73 tools, a real model — against a throwaway app, then scores
what came out:

  • `ai_builder.audit_app`, the same server-side check the prompt tells the
    agent to satisfy before declaring a build done. Mechanical, free, and it
    names what broke rather than just lowering a number.
  • one deepeval `GEval` over the resulting page JSON, for the composition
    judgement no mechanical check can make.

They are separate tests on purpose. When both fail you want to know whether the
app is broken or merely ugly, because they are fixed in completely different
places — one in a handler, one in the prompt.

Unlike the backend tier, these assert on the TOOL RESULT rather than on rows:
`audit_app`'s return value is the artefact under test, and it is the same value
the model sees.

See README.md for why this tier is opt-in and how to run one brief.
"""
from __future__ import annotations

import json

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

import app.system_tools  # noqa: F401 — importing registers every @register handler
from app.core.system_agents import SYSTEM_APP_BUILDER_AGENT_ID
from app.models.app import App
from app.models.report import Dashboard
from app.models.table import Table
from app.system_tools import registry

from .conftest import JUDGE_MODEL, api_key, load_briefs

BRIEFS = load_briefs()

# Skipped at the MARK, not inside a fixture, and that distinction matters: the
# backend tier's session-scoped autouse `create_tables` drops `schema public`
# before the first test runs, and a mark-skipped test never sets up fixtures at
# all. So with no key this tier costs nothing and — more to the point — leaves
# the database it was pointed at alone.
pytestmark = pytest.mark.skipif(
    not api_key(),
    reason="ANTHROPIC_API_KEY is not set — see qa/automation/evals/README.md",
)

#: How many times to say "continue" after a turn comes back `paused`.
#: `invoke` stops at the agent loop's iteration cap, and a whole app from one
#: sentence routinely needs more than one turn — the chat dock gets the same
#: treatment from a human clicking send again. Capped so a model stuck in a
#: loop costs a bounded amount of money rather than an open-ended amount.
MAX_CONTINUATIONS = 4

CONTINUE = "Continue where you left off. Don't repeat work you have already done."


async def _turn(
    db: AsyncSession, app_id: str, actor_id: str, prompt: str
) -> list[str]:
    """One builder turn, resumed while the agent loop says it ran out of room.

    Exactly the entry the chat dock uses — same agent id, same session id, so
    the history the model sees on turn two is the history it would see in the
    product.

    Returns the tool names called, in order, across every turn it took. That
    list is the only view of what the agent *did* as opposed to what it left
    behind, and it is what makes "did it call audit_app" answerable.
    """
    from app.services.agent_service import AgentService

    called: list[str] = []
    for attempt in range(MAX_CONTINUATIONS + 1):
        result = await AgentService(db).invoke(
            agent_id=SYSTEM_APP_BUILDER_AGENT_ID,
            user_input=prompt if attempt == 0 else CONTINUE,
            app_id=app_id,
            actor_id=actor_id,
            session_id=f"eval-{app_id}",
        )
        called.extend(tc["tool_name"] for tc in result.tool_calls)
        if result.status != "paused":
            break
    return called


async def _audit(db: AsyncSession, app_id: str, actor_id: str) -> dict:
    """The audit as the agent would get it — not a re-implementation of it."""
    await db.commit()
    return await registry.dispatch(
        tool_name="ai_builder.audit_app",
        db=db,
        app_id=app_id,
        actor_id=actor_id,
        input_data={},
    )


async def _table_names(db: AsyncSession, app_id: str) -> set[str]:
    """Every table in the app's org — tables have no owning app, so the org is
    the only scope there is. Each eval builds into its own fresh org, so this
    is still just what the builder made."""
    rows = (await db.execute(
        select(Table.name).where(
            Table.org_id == select(App.org_id).where(App.id == app_id).scalar_subquery()
        )
    )).scalars().all()
    return set(rows)


async def _pages(db: AsyncSession, app_id: str) -> list[dict]:
    """The built pages, as the renderer reads them.

    Only name and layout go to the judge. Ids and timestamps are noise that
    pushes the part worth reading out of the context window, and a judge given
    row counts starts grading data volume instead of composition.
    """
    rows = (await db.execute(
        select(Dashboard).where(Dashboard.app_id == app_id).order_by(Dashboard.created_at)
    )).scalars().all()
    return [{"name": d.name, "layout": d.layout or {}} for d in rows]


def _judge():
    """A GEval metric scoring page composition, judged by a different model.

    The steps are deliberately about what `audit_app` cannot see. Anything
    mechanically checkable belongs in the audit, where it is free, repeatable
    and able to name the exact resource — not in an LLM's opinion. The last
    step says so to the judge, because a model handed a JSON layout will
    otherwise spend its score on missing widgets the audit already caught.
    """
    from deepeval.metrics import GEval
    from deepeval.models import AnthropicModel
    # `SingleTurnParams`, not the `LLMTestCaseParams` alias every older example
    # uses — that one is deprecated in deepeval 4.x and warns on import.
    from deepeval.test_case import SingleTurnParams

    return GEval(
        name="Page composition",
        model=AnthropicModel(model=JUDGE_MODEL, api_key=api_key()),
        threshold=0.7,
        evaluation_params=[SingleTurnParams.INPUT, SingleTurnParams.ACTUAL_OUTPUT],
        evaluation_steps=[
            "Read the input as a user's description of the app they asked for, "
            "and the output as the JSON layout of the pages that were built.",
            "Judge whether each page OPENS with something worth looking at — a "
            "headline figure, a board, a grid — rather than with a text widget "
            "that only repeats the page's own name.",
            "Judge whether the page has a shape: KPI tiles grouped into one "
            "strip rather than stacked one per row, charts paired side by side "
            "at matching width, the detail grid below the summary and not "
            "above it.",
            "Judge whether every number on the page has somewhere to go — a "
            "count tile above a grid of the same records is useful, a count "
            "tile with nothing under it is a dead end.",
            "Judge whether the pages taken together cover what the user asked "
            "for, and whether each page is about one thing rather than being a "
            "dumping ground.",
            "Do NOT penalise anything a schema check would catch — a missing "
            "widget, a broken binding, an empty table. Those are scored "
            "separately. Judge composition only.",
        ],
    )


@pytest.mark.parametrize("brief", BRIEFS, ids=[b["name"] for b in BRIEFS])
async def test_the_builder_hands_over_an_app_with_nothing_broken_in_it(
    brief, db_session, eval_app
):
    app_id, actor_id = eval_app

    called = await _turn(db_session, app_id, actor_id, brief["prompt"])
    if brief["follow_up"]:
        called += await _turn(db_session, app_id, actor_id, brief["follow_up"])

    audit = await _audit(db_session, app_id, actor_id)
    kinds = sorted({f["kind"] for f in audit["findings"]})

    # Printed, not merely asserted: on a failure the kinds ARE the diagnosis,
    # and on a pass the warning list is how you notice quality drifting a
    # release before it turns into a blocker.
    print(f"\n[{brief['name']}] {len(called)} tool calls, "
          f"blockers={audit['blockers']} warnings={audit['warnings']} "
          f"kinds={kinds}")

    # Asserted separately from the blocker count, because the two fail for
    # different reasons and want different fixes: a clean app the agent never
    # audited is luck, and the next prompt edit spends it. This one is about
    # the FINISHING stop condition holding, not about the app.
    # Matched on the suffix: the loop sends Anthropic a SAFE name, so what
    # comes back is `ai_builder_audit_app`, not the registry's dotted one
    # (`_safe_tool_name`, agent_loop_service.py).
    assert any(name.endswith("audit_app") for name in called), (
        f"{brief['name']}: the agent finished without ever calling audit_app — "
        f"the FINISHING section of the system prompt is not landing. Called: "
        f"{sorted(set(called))}"
    )

    blockers = [f for f in audit["findings"] if f["severity"] == "blocker"]
    assert not blockers, (
        f"{brief['name']}: the agent called audit_app and handed the app over "
        f"anyway, with {len(blockers)} blocker(s) still outstanding.\n"
        + "\n".join(f"  • {f['kind']}: {f['message']}" for f in blockers)
    )
    assert audit["ready"] is True, f"{brief['name']}: audit_app says not ready"

    assert audit["warnings"] <= brief["max_warnings"], (
        f"{brief['name']}: {audit['warnings']} warnings against a budget of "
        f"{brief['max_warnings']} — {kinds}"
    )

    built = await _table_names(db_session, app_id)
    missing = [t for t in brief["expect_tables"] if t not in built]
    assert not missing, (
        f"{brief['name']}: asked for {missing}, built {sorted(built)}"
    )


@pytest.mark.parametrize("brief", BRIEFS, ids=[b["name"] for b in BRIEFS])
async def test_the_builder_composes_pages_a_person_would_want_to_look_at(
    brief, db_session, eval_app
):
    """The half of quality no row comparison reaches."""
    from deepeval.test_case import LLMTestCase

    app_id, actor_id = eval_app

    await _turn(db_session, app_id, actor_id, brief["prompt"])
    pages = await _pages(db_session, app_id)
    assert pages, f"{brief['name']}: no pages were built at all"

    # `a_measure`, not `measure`: the sync entry point drives the metric's own
    # async_mode through `run_until_complete`, which raises inside pytest-
    # asyncio's already-running loop.
    metric = _judge()
    await metric.a_measure(LLMTestCase(
        input=brief["prompt"],
        actual_output=json.dumps(pages, indent=2, default=str),
    ))

    print(f"\n[{brief['name']}] composition {metric.score:.2f} — {metric.reason}")
    assert metric.is_successful(), (
        f"{brief['name']}: composition scored {metric.score:.2f} against a "
        f"{metric.threshold} threshold.\n{metric.reason}"
    )
