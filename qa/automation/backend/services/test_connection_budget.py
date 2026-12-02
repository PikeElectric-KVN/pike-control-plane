"""Verification item 12 — the startup connection-budget guard.

`assert_connection_budget` runs in `lifespan` before anything opens a
connection, and its whole job is to convert a configuration mistake into a
refused boot. The failure it replaces is `FATAL: sorry, too many clients
already`, which shows up during a scale-out under load — the moment a
deployment is least able to absorb it, and with a message that points at
Postgres rather than at the pool arithmetic that caused it.

So the thing worth testing is not that the arithmetic is right in the abstract;
it is that a deployment configured past its cap *fails*, and that the message
says enough to fix it. These are pure-arithmetic tests over `settings` — no
database, no engines built.
"""
from __future__ import annotations

import pytest

from app.core.config import settings
from app.db.routing import assert_connection_budget, connection_budget


@pytest.fixture
def budget_settings(monkeypatch):
    """Isolate every setting the budget reads.

    `settings` is a process-wide singleton shared with the rest of the suite,
    so each knob is set explicitly rather than assuming a default — and
    restored by monkeypatch on the way out.
    """

    def _apply(**overrides):
        base = {
            "DATABASE_URL": "postgresql+asyncpg://u:p@control.db:5432/pike",
            "DB_SHARD_DSNS": "",
            "DEFAULT_SHARD_ID": "shard0",
            "DB_POOL_SIZE": 5,
            "DB_MAX_OVERFLOW": 10,
            "DB_SHARD_POOL_SIZE": 3,
            "DB_SHARD_MAX_OVERFLOW": 5,
            "DB_SHARD_REPLICA_DSNS": "",
            "DB_REPLICA_POOL_SIZE": 2,
            "DB_REPLICA_MAX_OVERFLOW": 2,
            "BACKEND_MAX_REPLICAS": 1,
            "DB_MAX_USER_CONNECTIONS": 0,
        }
        base.update(overrides)
        for key, value in base.items():
            monkeypatch.setattr(settings, key, value)

    return _apply


def test_budget_is_off_until_the_operator_names_the_tier(budget_settings):
    """`DB_MAX_USER_CONNECTIONS` of 0 disables the check.

    Only the operator knows the server tier, and a wrong default here would
    either fail correct deployments or pass over-committed ones. Silence is the
    honest answer when nobody has said what the cap is.
    """
    budget_settings(DB_MAX_USER_CONNECTIONS=0, BACKEND_MAX_REPLICAS=1000)
    assert_connection_budget()  # absurdly over-committed, but no cap declared


def test_shards_on_one_server_share_that_server_s_cap(budget_settings):
    """`max_connections` is enforced per SERVER, not per database.

    Two shards hosted on one Postgres server must add up against one cap.
    Counting per database is the mistake that makes a budget look fine right up
    until the server refuses connections.
    """
    budget_settings(
        DB_SHARD_DSNS=(
            "shard1=postgresql+asyncpg://u:p@big.db:5432/s1;"
            "shard2=postgresql+asyncpg://u:p@big.db:5432/s2"
        ),
        DEFAULT_SHARD_ID="shard1",
    )
    budget = connection_budget()
    # 2 shards x (3 + 5) on one host, plus the control server on its own.
    assert budget["big.db:5432"] == 16
    assert budget["control.db:5432"] == 15


def test_the_control_shard_is_not_counted_twice(budget_settings):
    """A shard whose DSN *is* the control database shares the control engine.

    This is the single-database deployment, and adding a second pool for it
    would overstate the budget by the shard pool on every such deployment —
    i.e. on all of them today.
    """
    budget_settings(
        DB_SHARD_DSNS="shard0=postgresql+asyncpg://u:p@control.db:5432/pike",
        DEFAULT_SHARD_ID="shard0",
    )
    assert connection_budget() == {"control.db:5432": 15}


def test_too_many_shards_on_one_server_fails_the_boot(budget_settings):
    """Item 12 proper: configure past the cap and confirm the boot refuses.

    Six shards on one server at (3 + 5) each is 48 connections against a B1ms's
    35 — the exact shape of "spread the load by adding shards" done without
    adding servers.
    """
    shards = ";".join(
        f"shard{i}=postgresql+asyncpg://u:p@crowded.db:5432/s{i}" for i in range(1, 7)
    )
    budget_settings(
        DB_SHARD_DSNS=shards,
        DEFAULT_SHARD_ID="shard1",
        DB_MAX_USER_CONNECTIONS=35,
    )

    with pytest.raises(RuntimeError) as excinfo:
        assert_connection_budget()

    message = str(excinfo.value)
    # The message is the deliverable here. An operator reading it at 3am needs
    # to know WHICH server, HOW far over, and WHICH knobs move it — otherwise
    # the guard has only converted one unhelpful failure into another.
    assert "crowded.db:5432 needs 48" in message, message
    assert "DB_MAX_USER_CONNECTIONS is 35" in message, message
    for knob in ("DB_POOL_SIZE", "DB_SHARD_POOL_SIZE", "BACKEND_MAX_REPLICAS"):
        assert knob in message, f"{knob} missing from remediation advice: {message}"


def test_replica_count_multiplies_the_budget(budget_settings):
    """A pool is per process, so scaling out multiplies it.

    This is the case the guard exists for: the configuration is fine at one
    replica and fails at ten, and the failure lands during the scale-out rather
    than at deploy time. Same settings, only `BACKEND_MAX_REPLICAS` differs.
    """
    fits = dict(
        DB_SHARD_DSNS="shard1=postgresql+asyncpg://u:p@shard.db:5432/s1",
        DEFAULT_SHARD_ID="shard1",
        DB_MAX_USER_CONNECTIONS=100,
    )
    budget_settings(**fits, BACKEND_MAX_REPLICAS=1)
    assert_connection_budget()  # 15 control, 8 shard — comfortable

    budget_settings(**fits, BACKEND_MAX_REPLICAS=10)
    with pytest.raises(RuntimeError, match=r"control\.db:5432 needs 150"):
        assert_connection_budget()


# ── Read replicas ────────────────────────────────────────────────────────────
#
# A standby pool is a real pool against a real server, and it is opened whether
# or not the shard's `reads_from_replica` policy happens to be on — the policy
# is a switch an operator flips during an incident, and the budget has to hold
# when they do. So these tests set no policy at all: configuring the DSN is
# what has to be enough to make the connections show up.


def test_a_standby_gets_its_own_cap_line(budget_settings):
    """A replica is a different server, so it has a different `max_connections`.

    Folding it into the writer's line would both overstate the writer and hide
    an over-committed standby — the one that is usually the smaller machine.
    """
    budget_settings(
        DB_SHARD_DSNS="shard1=postgresql+asyncpg://u:p@writer.db:5432/s1",
        DB_SHARD_REPLICA_DSNS="shard1=postgresql+asyncpg://u:p@standby.db:5432/s1",
        DEFAULT_SHARD_ID="shard1",
    )
    assert connection_budget() == {
        "control.db:5432": 15,   # 5 + 10
        "writer.db:5432": 8,     # 3 + 5
        "standby.db:5432": 4,    # 2 + 2
    }


def test_a_replica_colocated_with_its_writer_sums_onto_one_line(budget_settings):
    """Two DSNs, one server, one cap.

    This is how the layer gets tried out first — point the "replica" at a
    second database on the machine you already have. It costs connections on
    that machine, and counting it separately would say it did not.
    """
    budget_settings(
        DB_SHARD_DSNS="shard1=postgresql+asyncpg://u:p@one.db:5432/s1",
        DB_SHARD_REPLICA_DSNS=(
            "shard1=postgresql+asyncpg://u:p@one.db:5432/s1_ro,"
            "postgresql+asyncpg://u:p@one.db:5432/s1_ro2"
        ),
        DEFAULT_SHARD_ID="shard1",
    )
    # 8 for the shard writer + 4 + 4 for the two standbys, all on one server.
    assert connection_budget() == {"control.db:5432": 15, "one.db:5432": 16}


def test_the_replica_knobs_are_named_when_a_standby_is_over_cap(budget_settings):
    """The remediation sentence has to mention the pool that caused it.

    An operator who has just added replicas and been refused a boot needs the
    message to point at the replica settings; the pre-replica text named only
    the writer knobs, which would send them to lower a pool that is not the
    problem.
    """
    replicas = ",".join(
        f"postgresql+asyncpg://u:p@small.db:5432/s1_ro{i}" for i in range(6)
    )
    budget_settings(
        DB_SHARD_DSNS="shard1=postgresql+asyncpg://u:p@writer.db:5432/s1",
        DB_SHARD_REPLICA_DSNS=f"shard1={replicas}",
        DEFAULT_SHARD_ID="shard1",
        DB_MAX_USER_CONNECTIONS=20,
    )

    with pytest.raises(RuntimeError) as excinfo:
        assert_connection_budget()

    message = str(excinfo.value)
    # 6 standbys x (2 + 2) = 24 against a cap of 20; the writer at 8 is fine and
    # must not be listed, or the operator shrinks the wrong pool.
    assert "small.db:5432 needs 24" in message, message
    assert "writer.db:5432" not in message, message
    for knob in ("DB_REPLICA_POOL_SIZE", "DB_REPLICA_MAX_OVERFLOW"):
        assert knob in message, f"{knob} missing from remediation advice: {message}"
