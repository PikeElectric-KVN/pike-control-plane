"""Fixtures for the builder evals — see README.md for what this tier is for.

The database fixtures are the backend tier's, not copies of them. An eval runs
the real `AgentLoopService` against a real app in a real Postgres schema, which
is exactly what `qa/automation/backend/conftest.py` already sets up — including
the disposable-database guard, which matters more here than anywhere, since an
eval commits a whole generated app rather than rolling back.

`backend.modules.conftest` comes along for `seeded_system_agent`: the backend
tier builds its schema with `Base.metadata.create_all`, which seeds no data, so
without it the App Builder agent row and its 73 tools simply do not exist and
every eval fails at `invoke` with "agent not found".

Those conftests live one directory over and `qa/automation` is not itself a
package, so it goes on `sys.path` explicitly rather than relying on pytest
having inserted it while collecting the other tier.
"""
from __future__ import annotations

import os
import sys
import uuid
from pathlib import Path

import pytest
import yaml
from sqlalchemy.ext.asyncio import AsyncSession

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

pytest_plugins = ["backend.conftest", "backend.modules.conftest"]

BRIEFS_DIR = Path(__file__).parent / "briefs"

#: The model doing the judging in the GEval metric — NOT the one under test.
#: Deliberately a different, stronger model than the builder's own default: a
#: judge that shares the generator's blind spots agrees with it.
JUDGE_MODEL = "claude-opus-5-5"


def api_key() -> str | None:
    return (os.getenv("ANTHROPIC_API_KEY") or "").strip() or None


def requires_key() -> None:
    """Skip, don't fail, with no key.

    This tier is opt-in and costs money. A developer running the whole of `qa/`
    without an Anthropic account should see it skipped, not see it red.

    The real guard is the module-level `skipif` in test_build_quality.py — a
    mark skips before any fixture is set up, which is what keeps the backend
    tier's database-dropping autouse fixture from firing on a keyless run. This
    stays as a backstop for any future fixture reached another way.
    """
    if not api_key():
        pytest.skip("ANTHROPIC_API_KEY is not set — see qa/automation/evals/README.md")


def load_briefs() -> list[dict]:
    """Every brief in `briefs/`, sorted so a failure names the same case twice.

    Parsed at collection time so a malformed YAML file fails loudly at startup
    rather than after twenty minutes of paid API calls.
    """
    briefs = []
    for path in sorted(BRIEFS_DIR.glob("*.yaml")):
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        missing = {"name", "prompt"} - set(data)
        if missing:
            raise ValueError(f"{path.name} is missing {sorted(missing)}")
        data.setdefault("max_warnings", 8)
        data.setdefault("expect_tables", [])
        data.setdefault("follow_up", None)
        data["_path"] = str(path)
        briefs.append(data)
    if not briefs:
        raise ValueError(f"no briefs found in {BRIEFS_DIR}")
    return briefs


@pytest.fixture
async def eval_app(db_session: AsyncSession, seeded_system_agent) -> tuple[str, str]:
    """A throwaway org + app the builder can build into, wired to Anthropic.

    The integration row is the part that is easy to forget: `resolve_llm` reads
    the app's `anthropic` integration, not the environment, so without it every
    eval fails identically with AI_NOT_CONFIGURED and tells you nothing about
    the builder.
    """
    from app.models.app_integration import ANTHROPIC
    from app.models.org import Org
    from app.models.user import User
    from app.schemas.app import AppCreate
    from app.services.app_service import AppService
    from app.services.integration_service import IntegrationService

    requires_key()

    uid = uuid.uuid4().hex[:8]
    org = Org(id=str(uuid.uuid4()), name=f"Eval Org {uid}", slug=f"eval-{uid}")
    user = User(
        id=str(uuid.uuid4()),
        email=f"eval-{uid}@example.com",
        hashed_password="x",
        full_name="Eval User",
    )
    db_session.add_all([org, user])
    await db_session.flush()

    app_row = await AppService(db_session).create_app(
        org.id, AppCreate(name=f"Eval App {uid}"), creator_user_id=user.id
    )
    await IntegrationService(db_session).upsert(
        app_row.id, ANTHROPIC, api_key(), {"provider": "anthropic"}, user.id,
    )
    return app_row.id, user.id
