"""The syntactic half of the AI-chat SQL guard — `app/services/ai_chat_service.py`.

`_referenced_relations` feeds an allowlist and `_scope_relations` swaps each
restricted table for a filtered subquery. Both are text-level, so the cases
that matter are the spellings a reference can take. A reference either half
misses is a table read without its row filter (or outside the org entirely),
so every miss here is a security bug, not a parse quirk. The behaviour against
real rows — counts, joins, hidden columns — is asserted in
`test_ai_builder_handlers.py`.
"""
from __future__ import annotations

import pytest

from app.core.errors import PikeException
from app.services.ai_chat_service import (
    _FORBIDDEN_SQL_FUNCS,
    _referenced_relations,
    _scope_relations,
)

SUB = {"org.pay": "SELECT id, emp FROM org.pay WHERE (x)"}


@pytest.mark.parametrize("sql, expected", [
    ("SELECT * FROM org.a", {"org.a"}),
    ('SELECT * FROM "org" . "a"', {"org.a"}),
    # The comma join `_RELATION_REF` alone never saw — neither allowlisted nor filtered.
    ("SELECT * FROM org.a x, org.b y WHERE x.id = y.id", {"org.a", "org.b"}),
    ("SELECT * FROM org.a x, pg_stats s", {"org.a", "pg_stats"}),
    # A comma after a join is still the same FROM list.
    ("SELECT * FROM org.a a JOIN org.b b ON b.id = a.id, org.c", {"org.a", "org.b", "org.c"}),
    ("SELECT x FROM org.a WHERE b IN (SELECT c FROM org.b, org.c)", {"org.a", "org.b", "org.c"}),
    ("UPDATE org.a SET x = 1 FROM org.b, public.users u", {"org.a", "org.b", "public.users"}),
    # Not relations: CTE names, set-returning functions, LATERAL, FROM inside
    # a function call, and anything inside a literal or a comment.
    ("WITH t AS (SELECT 1) SELECT * FROM t, org.a", {"org.a"}),
    ("SELECT * FROM org.a, LATERAL (SELECT 1) l, generate_series(1, 3) g", {"org.a"}),
    ("SELECT extract(year FROM d) FROM org.a", {"org.a"}),
    ("SELECT 'FROM public.users, x' FROM org.a -- , public.users", {"org.a"}),
])
def test_every_relation_a_statement_names_is_found(sql, expected):
    assert {n.lower() for n in _referenced_relations(sql)} == expected


@pytest.mark.parametrize("sql, rewritten", [
    ("SELECT count(*) FROM org.pay",
     "SELECT count(*) FROM (SELECT id, emp FROM org.pay WHERE (x)) AS pay"),
    ("SELECT p.emp FROM org.pay p",
     "SELECT p.emp FROM (SELECT id, emp FROM org.pay WHERE (x)) p"),
    ("SELECT * FROM org.e e LEFT JOIN org.pay AS p ON p.emp = e.id",
     "SELECT * FROM org.e e LEFT JOIN (SELECT id, emp FROM org.pay WHERE (x)) AS p ON p.emp = e.id"),
    ('SELECT * FROM "org"."pay" WHERE emp = 1',
     "SELECT * FROM (SELECT id, emp FROM org.pay WHERE (x)) AS pay WHERE emp = 1"),
])
def test_a_restricted_table_is_filtered_before_the_query_sees_it(sql, rewritten):
    assert _scope_relations(sql, SUB) == rewritten


@pytest.mark.parametrize("sql", [
    "SELECT * FROM org.e e, org.pay p WHERE p.emp = e.id",  # comma join
    "SELECT org.pay.emp FROM org.pay x",                    # schema-qualified column
])
def test_a_reference_the_rewrite_cannot_reach_is_refused(sql):
    """Fail closed: anything left naming the table after the rewrite would read
    it unfiltered."""
    with pytest.raises(PikeException) as exc:
        _scope_relations(sql, SUB)
    assert exc.value.code == "AI_SQL_UNSCOPED"


@pytest.mark.parametrize("sql", [
    "SELECT * FROM table_to_xml('public.users', true, false, '')",
    "SELECT query_to_xml('select * from public.users', true, false, '')",
    "SELECT set_config('search_path', 'public', false)",
    "SELECT pg_read_file('/etc/passwd')",
])
def test_functions_that_reach_around_the_allowlist_are_caught(sql):
    assert _FORBIDDEN_SQL_FUNCS.search(sql)
