"""Identifier helpers for per-app Postgres schemas and human-readable table names.

The slug rules here are deliberately strict so the resulting identifier is a
valid *unquoted* Postgres identifier (lowercase letters, digits, underscores,
not starting with a digit). That lets us interpolate `schema.table` directly
into raw SQL without quoting gymnastics.
"""
from __future__ import annotations

import re
from typing import Iterable

# Postgres identifier limit
PG_MAX_IDENT = 63

# Reserved schema-prefixes we never want to use or collide with
_RESERVED_SCHEMAS = {"public", "pg_catalog", "information_schema", "pg_toast"}


def slugify(name: str, *, max_len: int = PG_MAX_IDENT, fallback: str = "x") -> str:
    """Lowercase, [a-z0-9_]-only, no leading digit, max_len chars.

    Empty or all-stripped names collapse to `fallback`. Multiple underscores
    are collapsed and trimmed.
    """
    s = (name or "").strip().lower()
    s = re.sub(r"[^a-z0-9]+", "_", s)
    s = re.sub(r"_+", "_", s).strip("_")
    if not s:
        s = fallback
    if s[0].isdigit():
        s = f"_{s}"
    return s[:max_len]


def app_schema_name(app_name: str, app_id: str) -> str:
    """Build a per-app Postgres schema name: `app_{slug}_{shortid}`.

    LEGACY. Apps no longer own a schema — see `org_schema_name`. Kept because
    migration 191 needs to recompute the old names it is migrating away from.

    `shortid` = first 6 hex chars of the app's UUID (no dashes) — enough
    to avoid collisions across apps with the same slug while keeping the
    schema name short and readable.
    """
    shortid = app_id.replace("-", "")[:6].lower() or "000000"
    # Reserve "app_" prefix (4) + "_" (1) + shortid (6) = 11 chars
    slug_budget = PG_MAX_IDENT - 4 - 1 - len(shortid)
    slug = slugify(app_name, max_len=slug_budget, fallback="app")
    name = f"app_{slug}_{shortid}"
    # Defensive — slugify already guarantees this, but never collide with reserved
    if name in _RESERVED_SCHEMAS:
        name = f"app_x_{shortid}"
    return name


def org_schema_name(org_slug: str, org_id: str) -> str:
    """Build a per-org Postgres schema name: `org_{slug}_{shortid}`.

    The org — not the app — is the tenancy boundary: every app in an org
    shares this one schema, so cross-app tables (relationships, reports,
    lookups) live side by side instead of reaching across a foreign app's
    schema. Every table in the schema is visible to every app in the org.

    `shortid` = first 6 hex chars of the org's UUID (no dashes), same scheme
    as `app_schema_name` so the two are visually consistent during migration.
    """
    shortid = org_id.replace("-", "")[:6].lower() or "000000"
    # Reserve "org_" prefix (4) + "_" (1) + shortid (6) = 11 chars
    slug_budget = PG_MAX_IDENT - 4 - 1 - len(shortid)
    slug = slugify(org_slug, max_len=slug_budget, fallback="org")
    name = f"org_{slug}_{shortid}"
    if name in _RESERVED_SCHEMAS:
        name = f"org_x_{shortid}"
    return name


def unique_table_name(base: str, existing: Iterable[str]) -> str:
    """Pick a physical table name within a schema that doesn't collide.

    `base` is the slugified table name. `existing` is the set of physical
    table names already in the same schema (unqualified). Appends `_2`,
    `_3`, ... on collision.

    Scope note: since tables are provisioned into the *org* schema, `existing`
    must be every table base already claimed across the org — not just the
    creating app's. Two apps that each define "Customers" get `customers` and
    `customers_2`; to genuinely *share* one table, both apps just reference it
    — org tables need no per-app opt-in.
    """
    existing_set = {e.lower() for e in existing}
    if base not in existing_set:
        return base
    n = 2
    while True:
        candidate = f"{base[: PG_MAX_IDENT - len(str(n)) - 1]}_{n}"
        if candidate not in existing_set:
            return candidate
        n += 1


def unique_display_table_name(name: str, existing: Iterable[str]) -> str:
    """Pick a table's *logical* name so it stays unique within its org.

    The companion to `unique_table_name`, which only guards the physical name.
    Table names must be unique per org — `TableService.create_table` raises
    ConflictError on a duplicate, and every by-name resolver (pickers, workflow
    `query_table()`, Builder AI) treats the name as an identifier. Import is
    the one path that writes `Table` rows without going through that service,
    so importing a bundle into an org that already has "Customers" must land a
    second table as "Customers 2" rather than a second row called "Customers"
    that no name lookup can tell apart.

    Comparison is case-insensitive and ignores surrounding whitespace, matching
    the check `create_table` performs.
    """
    existing_set = {e.strip().lower() for e in existing}
    if name.strip().lower() not in existing_set:
        return name
    n = 2
    while f"{name} {n}".strip().lower() in existing_set:
        n += 1
    return f"{name} {n}"


def unqualified(physical_table_name: str) -> str:
    """Return the table part of a `schema.table` name, or the whole thing
    if there's no schema prefix. Used to derive index/constraint names that
    must be valid unquoted identifiers."""
    if "." in physical_table_name:
        return physical_table_name.split(".", 1)[1]
    return physical_table_name


def junction_table_name(relationship_id: str, schema: str | None = None) -> str:
    """Physical name for an N:M relationship's junction table.

    `{schema}.jt_{rel_uuid}`, hyphens replaced so the identifier is valid
    unquoted. Pass the schema of either endpoint table — both endpoints of a
    relationship are in the same org, so the junction belongs there too. See
    `schema_of` for why leaving it in `public` is a problem.
    """
    bare = f"jt_{relationship_id.replace('-', '_')}"
    return f"{schema}.{bare}" if schema else bare


def schema_of(physical_table_name: str | None) -> str | None:
    """Return the schema part of a `schema.table` name, or None if unqualified.

    Used to place an org's *satellite* objects — junction tables and
    auto-number sequences — in the same schema as the tables they belong to.
    Anything that lands in `public` instead is shared by every org, which
    makes the org non-relocatable: it can't move to another database with its
    data, and two orgs' objects can collide on the same name.
    """
    if physical_table_name and "." in physical_table_name:
        return physical_table_name.split(".", 1)[0]
    return None
