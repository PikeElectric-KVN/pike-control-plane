import base64
import io
import json
import re
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import date, datetime, time, timezone
from decimal import Decimal
from typing import Any
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from openpyxl import Workbook, load_workbook

from app.audit.emitter import emit_event
from app.audit.events import EventCategory, EventType
from app.core.actor import ActorContext, load_actor
from app.core.errors import ConflictError, NotFoundError, ValidationError
from app.core.tokens import needs_user_profile, resolve_template
from app.core.logger import get_logger
from app.db.routing import commit_data_sessions, data_db
from app.repositories.table_repo import TableRepository
from app.services._naming import schema_of
from app.services.blob_cleanup_service import delete_record_attachments
from app.services.formula_service import apply_formulas
from app.services.validation_service import ValidationService
from app.models.workflow_queue import WorkflowQueueItem

logger = get_logger(__name__)

#: Postgres spells a unique-violation detail as
#: `Key (colname)=(value) already exists.` — the only place the offending column
#: is named, since the constraint name is generated and means nothing to a user.
_UNIQUE_DETAIL = re.compile(r"Key \((?P<cols>[^)]+)\)=\((?P<vals>.*)\) already exists", re.S)


@asynccontextmanager
async def _as_conflict() -> AsyncIterator[None]:
    """Turn a unique-constraint violation into a `ConflictError`.

    asyncpg's `UniqueViolationError` is not a `PikeException`, so without this a
    user typing a value that is already taken gets a bare 500 with no field name
    — nothing the form can render against the offending input.
    """
    try:
        yield
    except IntegrityError as exc:
        cause = getattr(exc, "orig", None)
        cause = getattr(cause, "__cause__", None) or cause
        if getattr(cause, "sqlstate", None) != "23505":
            raise
        match = _UNIQUE_DETAIL.search(getattr(cause, "detail", "") or "")
        if match:
            raise ConflictError(
                f"A record with this {match.group('cols')} already exists"
            ) from exc
        raise ConflictError("A record with these values already exists") from exc


@asynccontextmanager
async def _as_referenced() -> AsyncIterator[None]:
    """Backstop for a delete blocked by a foreign key the pre-check didn't know
    about (an FK created outside Pike's field metadata): a 409 with the
    referencing table, not a 500."""
    try:
        yield
    except IntegrityError as exc:
        cause = getattr(exc, "orig", None)
        cause = getattr(cause, "__cause__", None) or cause
        if getattr(cause, "sqlstate", None) != "23503":
            raise
        detail = getattr(cause, "detail", "") or ""
        table = getattr(cause, "table_name", None)
        where = f" (still referenced from {table})" if table else ""
        raise ConflictError(
            f"Can't delete this record — other records still link to it{where}. "
            "Delete or re-link those first."
            + (f" {detail}" if detail and not table else "")
        ) from exc


def _parse_sync_watermark(value: str) -> datetime:
    """Turn the `updated_since` query string into something asyncpg will bind.

    Physical record tables declare `updated_at TIMESTAMP` — *without* time zone
    (provisioning_service.py:351) — so the bound parameter has to be naive. A
    caller echoing back a timestamp we served may still include an offset, and
    comparing that to a naive column raises in the driver rather than in any
    handler, so offsets are normalized to UTC and dropped rather than rejected.

    A `Z` suffix is rewritten because `datetime.fromisoformat` only learned to
    accept it in 3.11 and this parse is the one place a client's own string
    reaches the driver.
    """
    text_value = value.strip()
    if text_value.endswith(("Z", "z")):
        text_value = f"{text_value[:-1]}+00:00"
    try:
        parsed = datetime.fromisoformat(text_value)
    except ValueError as exc:
        raise ValidationError(
            f"updated_since must be an ISO-8601 timestamp, got {value!r}"
        ) from exc
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(timezone.utc).replace(tzinfo=None)
    return parsed


# ── SVG-column normalization ────────────────────────────────────────────────
#
# The `svg` field type has a strict invariant: stored values are always
# raw `<svg>…</svg>` documents. Anything else a caller might write —
# raster data URIs from agents, legacy sidecar JSON, http URLs — gets
# converted to the canonical form before it lands in the DB. Browser
# upload paths do the same conversion, but enforcing it here means
# AI agents, workflow steps, REST clients, bulk imports, and any
# future write surface all get a consistent column contract for free.

_SIDECAR_MIME = 'application/x-pike-image+json'


def _xml_escape_attr(s: str) -> str:
    """Escape a string for use inside an XML attribute value."""
    return (
        s.replace('&', '&amp;')
         .replace('<', '&lt;')
         .replace('>', '&gt;')
         .replace('"', '&quot;')
    )


def _extract_shape_body(svg_str: str) -> str:
    """Pull just the inner content out of a `<svg>…</svg>` document."""
    if not svg_str:
        return ''
    m = re.search(r'<svg[^>]*>(.*)</svg>\s*$', svg_str, re.DOTALL)
    return m.group(1) if m else ''


def _wrap_raster_as_svg(raster_data_uri: str, shape_body: str = '') -> str:
    """Build a standalone `<svg>` document wrapping a raster image data
    URI as an `<image>` element. Uses Pillow to read JPEG/PNG/WebP
    dimensions so the viewBox is pixel-accurate. Optional `shape_body`
    is the inner content (marker defs + shape elements) of an existing
    SVG to overlay on top."""
    from PIL import Image  # Pillow is already a backend dep

    if not raster_data_uri.startswith('data:'):
        raise ValidationError(
            'svg column: expected data: URI for raster wrapping; '
            f'got {raster_data_uri[:60]}…'
        )
    _, _, b64 = raster_data_uri.partition('base64,')
    if not b64:
        raise ValidationError('svg column: image data URI missing base64 section')
    try:
        img_bytes = base64.b64decode(re.sub(r'\s+', '', b64), validate=False)
    except Exception as e:
        raise ValidationError(f'svg column: failed to decode image base64: {e}')
    try:
        img = Image.open(io.BytesIO(img_bytes))
        width, height = img.size
    except Exception as e:
        raise ValidationError(f'svg column: failed to read image dimensions: {e}')
    if width <= 0 or height <= 0:
        width, height = 1, 1
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" '
        f'viewBox="0 0 {width} {height}" width="{width}" height="{height}">'
        f'<image href="{_xml_escape_attr(raster_data_uri)}" x="0" y="0" '
        f'width="{width}" height="{height}" '
        f'preserveAspectRatio="none" data-original="true"/>'
        f'{shape_body}'
        f'</svg>'
    )


def _wrap_url_as_svg(url: str) -> str:
    """Wrap an http(s) image URL as a standalone SVG. We can't read
    dimensions without fetching the bytes, so use a generic viewBox the
    editor will refine on first load."""
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" '
        f'viewBox="0 0 1000 1000" width="1000" height="1000">'
        f'<image href="{_xml_escape_attr(url)}" x="0" y="0" '
        f'width="1000" height="1000" '
        f'preserveAspectRatio="xMidYMid meet" data-original="true"/>'
        f'</svg>'
    )


def normalize_svg_value(val) -> str | None:
    """Coerce any image-shaped value into a raw `<svg>…</svg>` document
    suitable for an `svg` column. Accepts:
      - existing `<svg>…</svg>` XML (pass-through)
      - `data:image/svg+xml;base64,…` (decode → raw XML)
      - `data:image/jpeg|png|webp|gif;base64,…` (wrap as <image>)
      - `data:application/x-pike-image+json;base64,…` legacy sidecar
        (extract original + svg shapes, build standalone)
      - http(s) URLs to images (reference as <image href=URL>)
    Empty / None → None. Anything else raises ValidationError so the
    caller learns the column type they're writing to has rules."""
    if val is None or val == '':
        return None
    if not isinstance(val, str):
        val = str(val)

    s = val.lstrip()

    # Already a raw SVG document — fast path, no work.
    if s.startswith('<svg'):
        return val

    # data:image/svg+xml — strip the wrapper, return raw XML.
    if re.match(r'^data:image/svg\+xml', s, re.IGNORECASE):
        idx = s.find('base64,')
        if idx != -1:
            b64 = s[idx + len('base64,'):]
            try:
                return base64.b64decode(re.sub(r'\s+', '', b64)).decode('utf-8')
            except Exception as e:
                raise ValidationError(
                    f'svg column: invalid base64 in svg+xml data URI: {e}'
                )
        # `data:image/svg+xml,<url-encoded>` form
        comma = s.find(',')
        if comma != -1:
            from urllib.parse import unquote
            return unquote(s[comma + 1:])
        raise ValidationError('svg column: malformed svg+xml data URI')

    # Legacy sidecar JSON wrapper — pull out original + svg, build standalone.
    if s.startswith(f'data:{_SIDECAR_MIME}'):
        idx = s.find('base64,')
        if idx == -1:
            raise ValidationError('svg column: sidecar data URI missing base64 section')
        b64 = s[idx + len('base64,'):]
        try:
            payload = json.loads(base64.b64decode(b64).decode('utf-8'))
        except Exception as e:
            raise ValidationError(f'svg column: failed to decode legacy sidecar: {e}')
        inner_svg = payload.get('svg') or ''
        original_uri = payload.get('original')
        # If the sidecar's svg already embeds the image, use as-is.
        if isinstance(inner_svg, str) and '<image' in inner_svg:
            return inner_svg
        # Otherwise rebuild: wrap original + overlay the sidecar's shape body.
        if original_uri:
            return _wrap_raster_as_svg(original_uri, _extract_shape_body(inner_svg))
        raise ValidationError(
            'svg column: legacy sidecar has neither standalone svg nor original image'
        )

    # Plain image data URI — wrap as standalone SVG with that raster.
    if re.match(r'^data:image/', s, re.IGNORECASE):
        return _wrap_raster_as_svg(s)

    # http(s) URL — reference without fetching.
    if s.startswith(('http://', 'https://')):
        return _wrap_url_as_svg(s)

    raise ValidationError(
        'svg column accepts only `<svg>…</svg>` XML, image data URIs, or '
        f'image URLs. Got: {s[:80]}{"…" if len(s) > 80 else ""}'
    )


def _json_safe(d: dict | None) -> dict | None:
    """Coerce non-JSON-serializable column values so the dict can be stored in a
    JSON column / sent to a workflow. datetime/date → ISO string; Decimal (from
    NUMERIC/decimal/currency columns, returned by asyncpg as Decimal) → float;
    uuid.UUID → str. Everything else passes through unchanged."""
    if d is None:
        return None
    out = {}
    for k, v in d.items():
        if isinstance(v, (datetime, date)):
            out[k] = v.isoformat()
        elif isinstance(v, Decimal):
            out[k] = float(v)
        elif isinstance(v, uuid.UUID):
            out[k] = str(v)
        else:
            out[k] = v
    return out


async def _resolve_runtime_id(
    db: AsyncSession,
    table_id: str,
    trigger_type: str,
) -> str | None:
    """Return the runtime that should execute a triggered workflow.

    Priority:
      1. The workflow's own runtime_id override (set per-workflow in the builder)
      2. The org's default runtime
      3. None (embedded runtime handles it)
    """
    try:
        from sqlalchemy import select
        from app.models.table import Table
        from app.models.app import App
        from app.models.runtime import Runtime
        from app.models.workflow import Workflow

        # The table names an org, not an app. Any app in that org is a valid
        # anchor for the runtime lookup below — they share one schema and one
        # shard — so take the org from the table and an app from the org.
        row = (await db.execute(
            select(Table.org_id, App.id)
            .join(App, App.org_id == Table.org_id)
            .where(Table.id == table_id)
            .order_by(App.created_at, App.id)
            .limit(1)
        )).first()
        if not row:
            return None
        org_id, app_id = row[0], row[1]

        # Check if any active workflow for this trigger has a runtime override
        wf = (await db.execute(
            select(Workflow.runtime_id)
            .where(
                Workflow.app_id == app_id,
                Workflow.table_id == table_id,
                Workflow.trigger_type == trigger_type,
                Workflow.is_active.is_(True),
                Workflow.runtime_id.isnot(None),
            )
            .limit(1)
        )).scalar_one_or_none()
        if wf:
            return wf

        # Fall back to org default runtime
        runtime = (await db.execute(
            select(Runtime).where(Runtime.org_id == org_id, Runtime.is_default.is_(True))
        )).scalar_one_or_none()
        return runtime.id if runtime else None
    except Exception:
        return None


async def _enqueue_workflow(
    db: AsyncSession,
    *,
    table_id: str,
    trigger_type: str,
    record: dict,
    before_record: dict | None = None,
) -> None:
    """Enqueue one job per matching standalone WorkflowTrigger."""
    try:
        from sqlalchemy import select
        from app.models.workflow import Workflow, WorkflowTrigger

        from app.models.workflow import Workflow, WorkflowTrigger, WorkflowRun
        from app.models.workflow_queue import WorkflowQueueItem as _WQI

        # Find all active standalone triggers that match this event
        triggers = (await db.execute(
            select(WorkflowTrigger)
            .join(Workflow, Workflow.id == WorkflowTrigger.workflow_id)
            .where(
                WorkflowTrigger.trigger_type == trigger_type,
                WorkflowTrigger.table_id == table_id,
                WorkflowTrigger.is_active.is_(True),
                Workflow.is_active.is_(True),
            )
        )).scalars().all()

        if not triggers:
            return

        for trigger in triggers:
            wf_id = trigger.workflow_id

            # ── Dependency check ─────────────────────────────────────────────
            if trigger.depends_on_workflow_id:
                # `workflow_runs` is on the shard holding the DEPENDED-ON
                # workflow's org, which need not be this record's: a dependency
                # can point at a workflow in another app.
                from app.db.routing import data_db_for_workflow

                dep_data = await data_db_for_workflow(db, trigger.depends_on_workflow_id)
                last_run = (await dep_data.execute(
                    select(WorkflowRun.status)
                    .where(WorkflowRun.workflow_id == trigger.depends_on_workflow_id)
                    .order_by(WorkflowRun.triggered_at.desc())
                    .limit(1)
                )).scalar_one_or_none()
                if last_run != "success":
                    logger.info("workflow skipped: dependency not satisfied", workflow_id=wf_id, depends_on=trigger.depends_on_workflow_id, dep_status=last_run)
                    continue

            # ── Concurrency check ─────────────────────────────────────────────
            if trigger.concurrency_policy in ("skip", "replace"):
                active = (await db.execute(
                    select(_WQI.id)
                    .where(_WQI.workflow_id == wf_id, _WQI.status.in_(["pending", "running"]))
                    .limit(1)
                )).scalar_one_or_none()

                if active:
                    if trigger.concurrency_policy == "skip":
                        logger.info("workflow skipped: already queued/running", workflow_id=wf_id)
                        continue
                    else:  # replace — cancel pending jobs, proceed to enqueue fresh
                        from sqlalchemy import update as sa_update
                        await db.execute(
                            sa_update(_WQI)
                            .where(_WQI.workflow_id == wf_id, _WQI.status == "pending")
                            .values(status="cancelled")
                        )

            # ── Resolve runtime ───────────────────────────────────────────────
            runtime_id = trigger.runtime_id
            if not runtime_id:
                wf = (await db.execute(select(Workflow).where(Workflow.id == wf_id))).scalar_one_or_none()
                runtime_id = wf.runtime_id if wf else None

            item = WorkflowQueueItem(
                id=str(uuid.uuid4()),
                workflow_id=wf_id,
                trigger_id=trigger.id,
                table_id=table_id,
                trigger_type=trigger_type,
                record=_json_safe(record),
                before_record=_json_safe(before_record),
                runtime_id=runtime_id,
            )
            db.add(item)

        await db.commit()
    except Exception as exc:
        logger.error("workflow enqueue failed", trigger_type=trigger_type, table_id=table_id, error=str(exc))
        await db.rollback()

_COL_RE = re.compile(r'^[^"\x00]+$')  # reject only double-quote and null — names are always double-quoted in SQL
_TBL_RE = re.compile(r'^[A-Za-z0-9_]+$')

# Field types that are text-searchable for global search
_TEXT_TYPES = {'text', 'email', 'url', 'phone', 'textarea', 'long_text', 'rich_text', 'string', 'varchar'}


def _validate_col(col: str | None, label: str = "column") -> str | None:
    """Reject column names that could be SQL-injected."""
    if col is None:
        return None
    if not _COL_RE.match(col):
        raise ValueError(f"Invalid {label} name: {col!r}")
    return col


# ── Multi-condition column filters ──────────────────────────────────────────
#
# The grid's type-aware filter row sends a list of conditions, each
# {"col": ..., "op": ..., "value"/"value2"/"values": ...}, which are ANDed
# together (and then ANDed with row-level security — never replacing it).
#
# The operator vocabulary matches the report builder's FILTER_OPS, plus `in`
# (multi-select checklists) and `between` (date and numeric ranges).

_FILTER_OPS = {
    'eq', 'neq', 'contains', 'gt', 'lt', 'gte', 'lte',
    'is_empty', 'is_not_empty', 'in', 'between',
}

_NUMERIC_TYPES = {'number', 'integer', 'int', 'float', 'decimal', 'currency', 'percent', 'rating'}
_DATE_TYPES = {'date'}
_DATETIME_TYPES = {'datetime', 'timestamp'}
_BOOL_TYPES = {'boolean', 'bool', 'checkbox'}


def _parse_time(val: Any) -> time | None:
    """A TIME column value from '08:55', '08:55:30', '8:55 AM' or a datetime.

    asyncpg binds TIME only from `datetime.time`; a string fails the whole
    insert with "'str' object has no attribute 'hour'".
    """
    if isinstance(val, time):
        return val
    if isinstance(val, datetime):
        return val.time()
    s = str(val).strip()
    try:
        return time.fromisoformat(s)
    except ValueError:
        pass
    for fmt in ("%H:%M", "%H:%M:%S", "%I:%M %p", "%I:%M:%S %p", "%I %p"):
        try:
            return datetime.strptime(s.upper(), fmt).time()
        except ValueError:
            continue
    try:
        # A full timestamp in a time column keeps its time of day.
        return datetime.fromisoformat(s.replace("Z", "+00:00")).time()
    except ValueError:
        return None


def _coerce_filter_value(raw: Any, field_type: str) -> Any:
    """Convert a filter value (always a string over the wire) to the Python
    type the column actually holds.

    Comparisons have to be done in the column's own type: a text-compared
    `"amount" >= '9'` would exclude 10, and asyncpg rejects a str bound to a
    numeric column outright. Anything that fails to parse falls back to the
    raw string so the DB — not this helper — decides it's invalid.
    """
    if raw is None:
        return None
    s = str(raw).strip()
    if s == '':
        return None
    try:
        if field_type in _NUMERIC_TYPES:
            return Decimal(s)
        if field_type in _DATE_TYPES:
            return date.fromisoformat(s[:10])
        if field_type in _DATETIME_TYPES:
            return datetime.fromisoformat(s.replace('Z', '+00:00'))
        if field_type in _BOOL_TYPES:
            return s.lower() in ('true', '1', 'yes', 'y', 't')
    except (ValueError, ArithmeticError):
        return s
    return s


def _build_filter_conditions(
    filters: list[dict], params: dict, field_types: dict[str, str],
) -> list[str]:
    """Turn the condition list into SQL fragments, binding every value as a
    parameter. Column names go through `_validate_col` and are double-quoted;
    operators are checked against a fixed allow-list — nothing from the request
    is ever interpolated into the SQL text.

    Conditions with nothing to compare against (an empty value on an operator
    that needs one) are skipped rather than erroring, so a half-filled range
    control doesn't blank the grid.
    """
    conditions: list[str] = []
    for i, f in enumerate(filters):
        if not isinstance(f, dict):
            continue
        col = _validate_col(f.get("col"), f"filters[{i}].col")
        op = str(f.get("op") or "").lower()
        if not col or op not in _FILTER_OPS:
            continue
        qcol = f'"{col.lower()}"'
        ftype = field_types.get(col.lower(), '')

        if op == 'is_empty':
            conditions.append(f"({qcol} IS NULL OR CAST({qcol} AS TEXT) = '')")
            continue
        if op == 'is_not_empty':
            conditions.append(f"({qcol} IS NOT NULL AND CAST({qcol} AS TEXT) <> '')")
            continue

        if op == 'in':
            values = [str(v) for v in (f.get("values") or []) if str(v).strip() != '']
            if not values:
                continue
            pk = f"flt_{i}"
            coerced = [_coerce_filter_value(v, ftype) for v in values]
            # Same `= ANY(:param)` form the lookup_matches branch uses.
            conditions.append(f"{qcol} = ANY(:{pk})")
            params[pk] = coerced
            continue

        if op == 'contains':
            val = str(f.get("value") or '').strip()
            if not val:
                continue
            pk = f"flt_{i}"
            # CAST so it works on non-text columns too, ILIKE so filtering is
            # case-insensitive (the legacy filter_val path is still LIKE).
            conditions.append(f"CAST({qcol} AS TEXT) ILIKE :{pk}")
            params[pk] = f"%{val}%"
            continue

        if op == 'between':
            lo = _coerce_filter_value(f.get("value"), ftype)
            hi = _coerce_filter_value(f.get("value2"), ftype)
            # A one-sided range is a legitimate half-filled Min/Max or From/To.
            if lo is not None and hi is not None:
                conditions.append(f"{qcol} BETWEEN :flt_{i}_lo AND :flt_{i}_hi")
                params[f"flt_{i}_lo"] = lo
                params[f"flt_{i}_hi"] = hi
            elif lo is not None:
                conditions.append(f"{qcol} >= :flt_{i}_lo")
                params[f"flt_{i}_lo"] = lo
            elif hi is not None:
                conditions.append(f"{qcol} <= :flt_{i}_hi")
                params[f"flt_{i}_hi"] = hi
            continue

        val = _coerce_filter_value(f.get("value"), ftype)
        if val is None:
            continue
        pk = f"flt_{i}"
        sql_op = {
            'eq': '=', 'gt': '>', 'lt': '<', 'gte': '>=', 'lte': '<=',
        }.get(op)
        if sql_op:
            conditions.append(f"{qcol} {sql_op} :{pk}")
        else:  # neq — IS DISTINCT FROM so NULL rows are "not equal" as users expect
            conditions.append(f"{qcol} IS DISTINCT FROM :{pk}")
        params[pk] = val
    return conditions


def _build_scope_subquery(scope_chain: list[dict], params: dict) -> str | None:
    """
    Build a nested IN subquery from a scope chain spec.

    scope_chain format (outermost hop first):
      [
        { "col": "phase_id",   "in_table": "tbl_phases" },   # current.col → intermediate.id
        { "col": "release_id", "in_table": "tbl_releases" }, # intermediate.col → next.id
        { "col": "project_id", "match_ids": ["uuid1"] }      # leaf: col IN (match_ids)
      ]

    Generates:
      "phase_id" IN (SELECT id FROM "tbl_phases"
        WHERE "release_id" IN (SELECT id FROM "tbl_releases"
          WHERE "project_id" IN ('uuid1')))
    """
    if not scope_chain:
        return None

    for entry in scope_chain:
        _validate_col(entry.get("col", ""))
        if "in_table" in entry and not _TBL_RE.match(entry["in_table"]):
            raise ValueError(f"Invalid table name: {entry['in_table']!r}")

    # Build innermost leaf condition
    last = scope_chain[-1]
    match_ids = last.get("match_ids") or []
    if not match_ids:
        return None
    sc_offset = sum(len(e.get("match_ids", [])) for e in scope_chain[:-1])
    keys = [f"sc_{sc_offset + i}" for i in range(len(match_ids))]
    for k, v in zip(keys, match_ids):
        params[k] = v
    condition = f'"{last["col"]}" IN ({", ".join(":" + k for k in keys)})'

    # 0-hop: single entry with match_ids — direct column filter, no subquery needed
    if len(scope_chain) == 1:
        return condition

    # Wrap each intermediate hop (from second-to-last backward, skipping outermost and leaf)
    for entry in reversed(scope_chain[1:-1]):
        condition = (
            f'"{entry["col"]}" IN (SELECT id FROM "{entry["in_table"]}" WHERE {condition})'
        )

    # Wrap outermost hop
    first = scope_chain[0]
    return f'"{first["col"]}" IN (SELECT id FROM "{first["in_table"]}" WHERE {condition})'


def _structured_predicate_fails(predicate: dict | None, row: dict) -> bool:
    """For validation-kind rules: structured_predicate_json mirrors the SQL
    contract — true means FAIL (rows returned). The predicate IS the
    "bad-state" condition; if it evaluates true against the row, the rule
    fails. Returns False (passes) when the predicate is empty/null."""
    if not isinstance(predicate, dict):
        return False
    return _evaluate_condition_tree(predicate, row)


def _to_number(v) -> float | None:
    """Coerce a row value to a float for numeric comparisons. Returns None
    when the value isn't number-like (lets `gt`/`lt` etc. silently no-op
    rather than raise)."""
    if v is None or v == "":
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _evaluate_condition_clause(clause: dict, values: dict) -> bool:
    """Evaluate one condition tree leaf — `{field_id|field, operator, value}`.

    Accepts either `field_id` (the canonical column name in this row dict)
    or `field` (alias used by some editors). Operator names match the
    frontend `evaluateVisibilityPredicate` helper, extended with numeric
    comparators and substring matching for the structured-predicate
    validation path.
    """
    import re as _re

    key = (clause.get("field_id") or clause.get("field") or "").strip()
    op = (clause.get("operator") or "eq").strip()
    expected = clause.get("value")
    actual = values.get(key)
    if op == "not_empty":
        return actual not in (None, "")
    if op == "empty":
        return actual in (None, "")
    a_str = "" if actual is None else str(actual)
    e_str = "" if expected is None else str(expected)
    if op == "eq":
        return a_str == e_str
    if op == "neq":
        return a_str != e_str
    if op == "contains":
        return e_str in a_str
    if op == "not_contains":
        return e_str not in a_str
    if op == "starts_with":
        return a_str.startswith(e_str)
    if op == "ends_with":
        return a_str.endswith(e_str)
    if op in ("gt", "gte", "lt", "lte"):
        a = _to_number(actual)
        e = _to_number(expected)
        # Match SQL three-valued logic: when either side can't be compared
        # numerically (NULL, empty string, non-numeric text), the comparison
        # is "unknown" and the predicate does NOT match. Critical for the
        # validation use case — otherwise every row with a null numeric
        # column trips numeric rules, blocking unrelated cell saves.
        if a is None or e is None:
            return False
        if op == "gt": return a > e
        if op == "gte": return a >= e
        if op == "lt": return a < e
        if op == "lte": return a <= e
    if op == "regex":
        try:
            return bool(_re.search(e_str, a_str))
        except _re.error:
            return False
    return False  # unknown operator → predicate does not match


def _evaluate_condition_tree(tree: dict, values: dict) -> bool:
    """Evaluate a `{all|any|not}` condition tree against the row.

    Mirrors the frontend `evaluateConditionTree` so server-side
    (defaults, validation) and client-side (visibility) stay in lockstep.
    `all`/`any` arrays may themselves contain nested trees or leaf clauses.
    """
    if not isinstance(tree, dict):
        return True
    if "not" in tree:
        return not _evaluate_condition_tree(tree["not"], values)
    if "all" in tree:
        return all(
            _evaluate_condition_tree(c, values) if isinstance(c, dict) and (("all" in c) or ("any" in c) or ("not" in c))
            else _evaluate_condition_clause(c, values)
            for c in (tree["all"] or [])
        )
    if "any" in tree:
        return any(
            _evaluate_condition_tree(c, values) if isinstance(c, dict) and (("all" in c) or ("any" in c) or ("not" in c))
            else _evaluate_condition_clause(c, values)
            for c in (tree["any"] or [])
        )
    # Bare clause at top level
    return _evaluate_condition_clause(tree, values)


class RecordService:
    def __init__(self, db: AsyncSession, acting_app_id: str | None = None):
        self.db = db
        self.table_repo = TableRepository(db)
        # Which app this work is being done AS, for audit attribution only.
        #
        # A table names an org, not an app, so it can no longer say which app a
        # record change belongs to. The HTTP routes know — `ActingApp.acting` —
        # and pass it here. Callers with no app context (workflow actions, the
        # builder agent) leave it None, and `audit_events.app_id` is nullable:
        # an honest null beats attributing the change to an arbitrary app.
        self.acting_app_id = acting_app_id

    async def _get_table(self, table_id: str):
        table = await self.table_repo.get_by_id(table_id)
        if not table:
            raise NotFoundError(f"Table {table_id} not found")
        return table

    async def _assert_writable(self, table_id: str, what: str) -> None:
        """Replicas of another org's shared table take no writes but the sync
        engine's (which writes SQL directly, not through this service)."""
        from app.services.share_guard import assert_table_not_replica
        assert_table_not_replica(await self._get_table(table_id), what)

    async def _data_db(self, table_id: str) -> AsyncSession:
        """Session for this table's RECORD data — the org's shard.

        `self.db` stays the CONTROL session and keeps serving every metadata
        read in this class (fields, views, rules, formulas). Only statements
        that name the physical table, or a table that moved with it, go
        through here.

        In a single-database deployment this *is* `self.db`, so the split
        costs nothing until an org actually moves. Never committed here: see
        `app.db.routing.commit_data_sessions` for the ordering.
        """
        table = await self._get_table(table_id)
        return await data_db(self.db, table.org_id)

    async def get_record(self, table_id: str, record_id: str) -> dict | None:
        """Fetch a single record by id from its physical table. Returns None
        when the record doesn't exist. Used by the rule-evaluation helpers
        to load the existing row's column values (for table-scoped predicates
        and `only_on_change` diffs).
        """
        phys = await self._get_physical_name(table_id)
        result = await (await self._data_db(table_id)).execute(
            text(f"SELECT * FROM {phys} WHERE id = :rid"), {"rid": record_id}
        )
        row = result.fetchone()
        return dict(row._mapping) if row else None

    async def _get_physical_name(self, table_id: str) -> str:
        table = await self._get_table(table_id)
        return table.physical_table_name

    async def _get_formula_fields(self, table_id: str) -> list[tuple[str, str, dict | None, str | None]]:
        """Return list of `(field_name, expression, condition_json_or_none,
        output_type)` for every column that should be computed on read.

        `output_type` makes the computed value type-aware: it is the formula
        column's `result_format` (e.g. number/currency/date) or, for a rule that
        computes into a real typed column, that column's own `field_type`. The
        evaluator coerces the result to it (see `coerce_formula_result`).

        Sources, each entry independently honoring a per-row gate:

          1. `Field.formula` — the stored formula on a `formula`-typed column.
             condition_json is None (no gate).
          2. Formula-kind rule with `formula_expression` bound at
             `grid_column` to ANY column on this table (not just formula-typed
             ones — a plain column shown "Render as = Formula" qualifies).
             Overrides source #1's expression for that column.
          3. Formula-kind rule with `formula_set_json` bound to this table —
             via a table-scope binding, the rule's own `table_id`, OR a
             `grid_column` binding to one of this table's columns. Expands to
             one entry per `{field, expression}`, so a single rule can compute
             several derived columns.

        A grid-column-bound formula rule on a *non-formula* column previously
        fell through all sources (source #2 only matched formula-typed columns;
        source #3 only matched table-scope bindings), so its column never
        computed and showed its stored 0/blank — e.g. a `total_cost` decimal
        column with a Formula Rule bound in the data-grid builder.

        Sources 2 and 3 (and view-backed rules) count only rules of the acting
        app: a formula rule belongs to the app it was made in. Source 1, the
        column's own formula, is table-wide and applies in every app.

        The per-row gate is evaluated by `apply_formulas`; this function is
        purely metadata assembly.
        """
        # All columns on the table — we need every name to match grid_column
        # bindings (which can target any column, not just formula-typed ones).
        result = await self.db.execute(
            text("SELECT id, name, field_type, formula, result_format FROM fields WHERE table_id = :tid"),
            {"tid": table_id},
        )
        all_fields = [(row[0], row[1], row[2], row[3], row[4]) for row in result.fetchall()]
        all_names = [f[1] for f in all_fields] or [""]
        # A grid_column binding names its column by name (the data-grid
        # builder) or by field id (the App Builder's `apply_to`, forms) — the
        # validation/default path accepts both, and so must this one.
        id_to_name = {f[0]: f[1] for f in all_fields}
        binding_keys = all_names + list(id_to_name.keys())
        formula_fields = [(f[0], f[1], f[3]) for f in all_fields if f[2] == "formula" and f[3]]

        # Per-column output type: a formula column coerces to its result_format;
        # a rule-computed real column coerces to that column's own field_type.
        field_meta = {f[1]: (f[2], f[4]) for f in all_fields}

        def out_type_for(name: str) -> str | None:
            ftype, rfmt = field_meta.get(name, (None, None))
            return (rfmt or None) if ftype == "formula" else ftype

        # Source #2 — single-expression formula rules bound at grid_column to
        # any column on this table.
        single_overrides: dict[str, tuple[str, dict | None]] = {}
        override_rows = (await self.db.execute(
            text(
                "SELECT rb.scope_id, r.formula_expression, r.condition_json "
                "FROM rule_bindings rb JOIN rules r ON r.id = rb.rule_id "
                "WHERE rb.scope = 'grid_column' "
                "AND r.kind = 'formula' "
                "AND r.formula_expression IS NOT NULL "
                # Formula rules now author via formula_set_json and save
                # formula_expression = '' (empty, not NULL). An empty string is
                # not a formula — including it made the bound column evaluate ''
                # → '#ERROR'. Skip blanks so only real expressions apply here.
                "AND btrim(r.formula_expression) <> '' "
                # Scoped to this table for the same reason as
                # `_get_view_formula_columns`: a grid_column binding names a
                # column, and column names repeat across tables, so without
                # this another table's rule computes into the same-named column
                # here. NULL table_id = unscoped, app-wide as before.
                "AND (r.table_id IS NULL OR r.table_id = :tid) "
                "AND rb.scope_id = ANY(:names) "
                # Formula rules belong to the app they were made in, like
                # default and validation rules; the column's own formula is the
                # table-wide definition every app shares.
                "AND r.app_id = :app"
            ),
            {"names": binding_keys, "tid": table_id, "app": self.acting_app_id or ""},
        )).fetchall()
        single_overrides = {id_to_name.get(row[0], row[0]): (row[1], row[2]) for row in override_rows}

        # Resolve to one expression per column with explicit precedence. A rule
        # can carry BOTH a modern per-column `formula_set_json` field-assignment
        # AND a legacy single `formula_expression` (a fallback the editor shows
        # as "used when bound to a formula column", often left at a placeholder
        # like "0"). The explicit field-assignment must win, otherwise a stray
        # legacy "0" silently overrides the real formula → the column reads 0.
        #
        #   priority 3  formula_set_json field assignment   (modern, explicit)
        #   priority 2  grid_column single formula_expression (legacy fallback)
        #   priority 1  the column's own stored Field.formula
        by_col: dict[str, tuple[int, str, dict | None]] = {}

        def put(name: str, expr: str, cond: dict | None, prio: int) -> None:
            if name not in by_col or by_col[name][0] < prio:
                by_col[name] = (prio, expr, cond)

        # Priority 1 — the formula-typed column's own stored formula.
        for _id, name, base_formula in formula_fields:
            put(name, base_formula, None, 1)
        # Priority 2 — grid_column single-expression rule bound to any column.
        for col, (expr, cond) in single_overrides.items():
            put(col, expr, cond, 2)

        # Priority 3 — formula_set_json field assignments: table-scope binding,
        # the rule's own table_id, OR a grid_column binding to a table column.
        # (No SELECT DISTINCT — json columns have no equality operator in
        # Postgres; duplicates collapse via `by_col`.)
        set_rows = (await self.db.execute(
            text(
                "SELECT r.formula_set_json, r.condition_json "
                "FROM rule_bindings rb JOIN rules r ON r.id = rb.rule_id "
                "WHERE r.kind = 'formula' "
                "AND r.formula_set_json IS NOT NULL "
                # Same table guard as the two queries above — a grid_column
                # binding carries a bare column name, so another table's rule
                # must not reach this table through a shared name.
                "AND (r.table_id IS NULL OR r.table_id = :tid) "
                "AND r.app_id = :app "
                "AND (r.table_id = :tid "
                "     OR (rb.scope = 'table' AND rb.scope_id = :tid) "
                "     OR (rb.scope = 'grid_column' AND rb.scope_id = ANY(:names)))"
            ),
            {"tid": table_id, "names": binding_keys, "app": self.acting_app_id or ""},
        )).fetchall()
        for set_json, cond in set_rows:
            if not isinstance(set_json, list):
                continue
            for entry in set_json:
                if not isinstance(entry, dict):
                    continue
                fname = (entry.get("field") or "").strip()
                expr = (entry.get("expression") or "").strip()
                if fname and expr:
                    put(fname, expr, cond, 3)

        return [(name, expr, cond, out_type_for(name)) for name, (_prio, expr, cond) in by_col.items()]

    async def _get_view_formula_columns(self, table_id: str) -> list[tuple[str, str, str | None]]:
        """Columns computed by a view-backed formula rule — a formula-kind rule
        with a `view_id`, bound at grid_column to a column on this table.
        Returns [(column_name, view_sql, view_param_column)]. The view SQL is
        evaluated per record (its `{}` filled from view_param_column, and any
        `:colon` params bound from the row) and its first scalar fills the
        column."""
        rows = (await self.db.execute(
            text(
                "SELECT rb.scope_id, v.sql_query, r.view_param_column "
                "FROM rule_bindings rb "
                "JOIN rules r ON r.id = rb.rule_id "
                "JOIN views v ON v.id = r.view_id "
                "WHERE r.kind = 'formula' AND r.view_id IS NOT NULL "
                "AND rb.disabled = false "
                "AND rb.scope = 'grid_column' "
                # A grid_column binding identifies its target by column NAME,
                # which is only unique within a table — so matching on the name
                # alone pulls in every rule in the app that happens to bind the
                # same name. A "Project Est Hours Rollup" bound to `est_hours`
                # on projects was therefore also computing `est_hours` on
                # user_stories, running `… WHERE project_id = :id` with a story
                # id and overwriting the correct rollup with 0. The rule's own
                # table_id is the only disambiguator available; NULL means
                # "unscoped", which stays app-wide as before.
                "AND (r.table_id IS NULL OR r.table_id = :tid) "
                # By name (data-grid builder) or by field id (App Builder
                # `apply_to`); ids are mapped back to the column name below.
                "AND (rb.scope_id IN (SELECT name FROM fields WHERE table_id = :tid) "
                "     OR rb.scope_id IN (SELECT id FROM fields WHERE table_id = :tid)) "
                "AND r.app_id = :app"
            ),
            {"tid": table_id, "app": self.acting_app_id or ""},
        )).fetchall()
        if not rows:
            return []
        names = dict((await self.db.execute(
            text("SELECT id, name FROM fields WHERE table_id = :tid"), {"tid": table_id},
        )).fetchall())
        return [(names.get(row[0], row[0]), row[1], row[2]) for row in rows]

    async def _apply_view_formulas(self, table_id: str, rows: list[dict]) -> None:
        """Compute view-backed formula columns on each record (read path): run
        the linked view's SQL per row, binding the row's values, and write the
        resulting scalar into the column. Errors surface as '#ERROR: <reason>'
        plus `_formula_errors`, matching apply_formulas so the grid/form shows a
        real indicator.

        NOTE: this is one query per (row, column). Fine for a page of records;
        heavy datasets should prefer Pike-expression formulas. The per-row
        condition gate is not applied here (view formulas always compute).
        """
        if not rows:
            return
        cols = await self._get_view_formula_columns(table_id)
        if not cols:
            return
        from app.services.view_service import ViewService
        vs = ViewService(self.db)
        for record in rows:
            errs = dict(record.get("_formula_errors") or {})
            for col, view_sql, param_col in cols:
                val, err = await vs.run_record_scalar(view_sql, record, param_col)
                if err:
                    record[col] = f"#ERROR: {err}"
                    errs[col] = err
                else:
                    record[col] = val
                    # This runs AFTER apply_formulas, so a column covered by
                    # both a Pike expression and a view-backed rule ends up with
                    # the view's value — the expression's error must go with it.
                    # Leaving it stranded made the grid render a red #ERROR
                    # badge (it keys off `_formula_errors`, not the cell value)
                    # over a cell that had just been computed correctly.
                    errs.pop(col, None)
            if errs:
                record["_formula_errors"] = errs
            else:
                # Every error was superseded — drop the map rather than leave an
                # empty dict, which renderers treat as "this row has errors".
                record.pop("_formula_errors", None)

    async def _evaluate_column_rules(
        self,
        table_id: str,
        fields: dict,
        actor_id: str | None = None,
        operation: str = "create",
        record_id: str | None = None,
    ) -> None:
        """Run validation rules bound to any column being written.

        Raises ValidationError aggregating every failing error-severity rule.
        Default-kind rules are applied earlier, before coercion, by
        `_apply_rule_defaults`.
        """
        # On create, empty `fields` is the common case (e.g. DataGrid's "Add
        # Record" button POSTs {}), and we still need to run default rules
        # to populate the row. Only short-circuit on update + empty payload
        # — nothing to validate, no defaults eligible.
        if not fields and operation != "create":
            return
        # Map column name ↔ field id so bindings scoped either way resolve.
        col_names = list(fields.keys())
        name_to_id_result = await self.db.execute(
            text("SELECT id, name FROM fields WHERE table_id = :tid"),
            {"tid": table_id},
        )
        rows = name_to_id_result.fetchall()
        all_field_ids: dict[str, str] = {row.name.lower(): row.id for row in rows}
        id_to_name: dict[str, str] = {row.id: row.name.lower() for row in rows}
        touched_ids = {all_field_ids[n] for n in col_names if n in all_field_ids}
        if not all_field_ids:
            return

        # Bulk-load grid_column bindings whose scope_id refers to any field on
        # this table. Historically the codebase has two conventions for the
        # scope_id of a `grid_column` binding:
        #   - field UUID  (matches form_field convention)
        #   - column name (matches DataGrid formula picker — see
        #     `_get_formula_fields` which queries by name)
        # The DataGrid Builder's RulesPicker uses the column name, so we need
        # to accept both shapes here or validation/default rules attached via
        # the grid silently never fire.
        from app.models.rule import Rule, RuleBinding
        from app.services.rule_service import RuleService, resolve_binding_params

        scope_id_candidates = list(all_field_ids.values()) + list(all_field_ids.keys())
        result = await self.db.execute(self._app_scoped(
            select(RuleBinding, Rule)
            .join(Rule, Rule.id == RuleBinding.rule_id)
            .where(
                RuleBinding.scope == "grid_column",
                RuleBinding.scope_id.in_(scope_id_candidates),
            )
            .order_by(RuleBinding.sort_order, RuleBinding.created_at),
            Rule,
        ))
        bindings_with_rules = result.all()
        if not bindings_with_rules:
            return

        # Normalize each binding's scope_id → column name so the rest of this
        # function can treat both id-keyed and name-keyed bindings uniformly.
        def _binding_col(b) -> str | None:
            sid = b.scope_id
            if sid in id_to_name:
                return id_to_name[sid]
            if isinstance(sid, str) and sid.lower() in all_field_ids:
                return sid.lower()
            return None

        # Pass 2: validations — only for columns the caller is writing,
        # since rules on untouched columns can't change anything for this op.
        # Aggregates ALL error-severity failures and raises a single
        # ValidationError with the joined messages, so the form/grid surfaces
        # every failure at once instead of one-at-a-time.
        rule_service = RuleService(self.db)
        ctx = dict(fields)
        existing_row: dict | None = None
        if operation == "update" and record_id:
            try:
                existing = await self.get_record(table_id, record_id)
                if isinstance(existing, dict):
                    existing_row = {k.lower(): v for k, v in existing.items() if not str(k).startswith("_")}
            except Exception:
                existing_row = None
        errors: list[str] = []
        touched_names = set(col_names)
        for binding, rule in bindings_with_rules:
            if getattr(rule, "kind", "validation") != "validation":
                continue
            # Gate by "is the bound column actually being written?" — works
            # for both id-scoped and name-scoped bindings (see _binding_col).
            bound_col = _binding_col(binding)
            if not bound_col or bound_col not in touched_names:
                continue
            # A column-NAME scope_id matches every table with that column;
            # only honour it for the rule's own table.
            if binding.scope_id not in id_to_name and rule.table_id and rule.table_id != table_id:
                continue
            fails, msg, severity = await self._run_validation_binding(
                rule_service, binding, rule, ctx, operation, existing_row,
            )
            if fails and severity == "error" and msg:
                errors.append(msg)
        if errors:
            from app.core.errors import ValidationError as _ValidationError
            raise _ValidationError(
                errors[0] if len(errors) == 1
                else "Validation failed:\n  - " + "\n  - ".join(errors)
            )

    async def _run_validation_binding(
        self, rule_service, binding, rule, row: dict, operation: str,
        existing_row: dict | None = None,
    ) -> tuple[bool, str | None, str]:
        """Evaluate one validation-rule binding. Returns
        `(fails, rendered_message, severity)`. Honors binding flags:

          - disabled  → skipped
          - fire_on   → skipped if it doesn't include the current operation
          - only_on_change → for update operations, skipped if the bound
            column's value didn't actually change (in-flight == existing).

        Predicate path:
          - prefers `structured_predicate_json` (Python-evaluated, no SQL)
          - falls back to `predicate_sql` via the rule service

        The contract is the same as before: failure means "predicate said
        the row is in a bad state".
        """
        if getattr(binding, "disabled", False):
            return (False, None, rule.severity)
        fire_on = getattr(binding, "fire_on", "always") or "always"
        if fire_on != "always" and fire_on != operation:
            return (False, None, rule.severity)
        if (
            operation == "update"
            and getattr(binding, "only_on_change", False)
            and existing_row is not None
            and binding.scope in ("grid_column", "form_field")
        ):
            # scope_id is either a field id (form_field convention) or a
            # column name (DataGrid convention). Resolve to a physical column
            # name either way, then compare in-flight vs existing values.
            from sqlalchemy import select as _select
            from app.models.field import Field as _F
            sid = binding.scope_id
            col: str | None = None
            field_row = (await self.db.execute(
                _select(_F.name).where(_F.id == sid)
            )).scalar_one_or_none()
            if field_row:
                col = field_row.lower()
            elif isinstance(sid, str):
                col = sid.lower()
            if col is not None:
                # Skip when the column isn't even in the write payload, or
                # its in-flight value equals the existing value.
                if col not in row:
                    return (False, None, rule.severity)
                if row.get(col) == existing_row.get(col):
                    return (False, None, rule.severity)

        # Structured predicate wins when populated.
        structured = getattr(rule, "structured_predicate_json", None)
        if isinstance(structured, dict) and structured:
            # The visual ConditionTreeBuilder stores each clause's field_id
            # as the field's UUID, but `row` is keyed by column name. Without
            # aliasing, every clause looks up None and most operators silently
            # treat the row as passing. Augment via rule_service so both
            # lookups work.
            augmented = await rule_service._augment_row_with_field_ids(
                getattr(rule, "table_id", None), row,
            )
            fails = _structured_predicate_fails(structured, augmented)
            msg = None
            if fails:
                msg = (
                    rule.error_message_template
                    or f'Rule "{rule.name}" failed.'
                )
            return (fails, msg, rule.severity)

        # SQL path (legacy / complex predicates).
        from app.services.rule_service import resolve_binding_params
        params = resolve_binding_params(binding, context=row)
        outcome = await rule_service.evaluate_rule(rule, params=params, row=row)
        fails = bool(outcome.get("fails"))
        msg = None
        if fails:
            msg = outcome.get("rendered_message") or (
                rule.error_message_template or f'Rule "{rule.name}" failed.'
            )
        return (fails, msg, rule.severity)

    async def _evaluate_table_rules(
        self,
        table_id: str,
        in_flight: dict,
        record_id: str | None,
        actor_id: str | None = None,
        operation: str = "create",
    ) -> None:
        """Run rules bound at the table level (scope='table', scope_id=table_id).

        Validation rules fire on EVERY row save regardless of which columns
        are touched (the row-level / cross-field contract, e.g.
        `end_date > start_date`). Table-scoped default rules are applied
        earlier, before coercion, by `_apply_rule_defaults`.

        For partial updates the in-flight `fields` dict only contains the
        columns the caller passed. To give the predicate the full row
        context (so it can reference any column), we hydrate the missing
        columns from the existing record when record_id is known.
        """
        from app.models.rule import Rule, RuleBinding
        from app.services.rule_service import RuleService

        result = await self.db.execute(self._app_scoped(
            select(RuleBinding, Rule)
            .join(Rule, Rule.id == RuleBinding.rule_id)
            .where(
                RuleBinding.scope == "table",
                RuleBinding.scope_id == table_id,
            )
            .order_by(RuleBinding.sort_order, RuleBinding.created_at),
            Rule,
        ))
        all_bindings = result.all()
        validation_bindings = [
            (b, r) for b, r in all_bindings
            if getattr(r, "kind", "validation") == "validation"
        ]
        if not validation_bindings:
            return

        # Build the full-row context: existing record values (if updating)
        # overlaid by in-flight changes. For inserts the in-flight dict IS
        # the full row.
        full_row: dict = {}
        if record_id:
            existing = await self.get_record(table_id, record_id)
            if isinstance(existing, dict):
                full_row.update({k: v for k, v in existing.items() if not k.startswith("_")})
        full_row.update(in_flight)
        if record_id and "id" not in full_row:
            full_row["id"] = record_id

        rule_service = RuleService(self.db)

        # For only_on_change comparisons, the existing row is the "before"
        # state and full_row is the "after" — but for table-scoped bindings
        # the scope_id isn't a column id, so only_on_change is a no-op here.
        existing_for_change = full_row if record_id else None
        errors: list[str] = []
        for binding, rule in validation_bindings:
            fails, msg, severity = await self._run_validation_binding(
                rule_service, binding, rule, full_row, operation, existing_for_change,
            )
            if fails and severity == "error" and msg:
                errors.append(msg)
        if errors:
            from app.core.errors import ValidationError as _ValidationError
            raise _ValidationError(
                errors[0] if len(errors) == 1
                else "Validation failed:\n  - " + "\n  - ".join(errors)
            )

    async def _get_field_type_map(self, table_id: str) -> dict[str, str]:
        """Return {field_name: field_type} for all non-formula fields in the table.
        Keys are lowercased so they match the lowercased payload keys produced
        by create_record / update_record — otherwise a mixed-case field name
        (e.g. `Number`) silently skips coercion and asyncpg rejects the value."""
        result = await self.db.execute(
            text("SELECT name, field_type FROM fields WHERE table_id = :tid AND field_type != 'formula'"),
            {"tid": table_id},
        )
        return {row[0].lower(): row[1] for row in result.fetchall()}

    async def _get_field_defaults(self, table_id: str) -> list[tuple[str, str, str]]:
        """Return [(field_name, field_type, default_value)] for fields with a non-null default."""
        result = await self.db.execute(
            text(
                "SELECT name, field_type, default_value FROM fields "
                "WHERE table_id = :tid AND default_value IS NOT NULL AND default_value != ''"
            ),
            {"tid": table_id},
        )
        return [(row[0], row[1], row[2]) for row in result.fetchall()]

    async def _get_required_field_names(self, table_id: str) -> list[str]:
        """Return names of fields where is_required=true, excluding system/PK fields
        (those are filled automatically) and formula fields (computed)."""
        result = await self.db.execute(
            text(
                "SELECT name FROM fields WHERE table_id = :tid AND is_required = true "
                "AND COALESCE(is_system, false) = false AND COALESCE(is_primary_key, false) = false "
                "AND field_type != 'formula'"
            ),
            {"tid": table_id},
        )
        return [row[0] for row in result.fetchall()]

    async def _get_readonly_field_names(self, table_id: str) -> set[str]:
        """Return names of fields that block interactive writes — either
        because they have `is_readonly=true` set explicitly, or because
        they're `sequence`-typed (always server-assigned).

        System/internal writers (workflows, imports) bypass this check by
        passing `actor_id=None`; only user-driven writes are stripped."""
        result = await self.db.execute(
            text(
                "SELECT name FROM fields WHERE table_id = :tid "
                "AND (COALESCE(is_readonly, false) = true OR field_type = 'sequence')"
            ),
            {"tid": table_id},
        )
        return {row[0] for row in result.fetchall()}

    async def _get_sequence_fields(self, table_id: str) -> list[tuple[str, str, dict]]:
        """Return [(field_id, field_name, sequence_config)] for every
        `sequence`-typed field on the table. Used by create_record to fill
        these columns with the next prefix-formatted counter value."""
        result = await self.db.execute(
            text(
                "SELECT id, name, sequence_config FROM fields "
                "WHERE table_id = :tid AND field_type = 'sequence'"
            ),
            {"tid": table_id},
        )
        rows = []
        for row in result.fetchall():
            cfg = row[2] or {}
            rows.append((row[0], row[1], cfg))
        return rows

    async def _apply_sequence_values(self, table_id: str, data: dict) -> dict:
        """For every sequence field on the table that has no value in `data`,
        call nextval() on the backing PG sequence and stamp `{prefix}{n}`."""
        seq_fields = await self._memo(
            ("sequence_fields", table_id), lambda: self._get_sequence_fields(table_id),
        )
        if not seq_fields:
            return data
        from app.services.provisioning_service import ProvisioningService
        prov = ProvisioningService(self.db)
        # Sequences live in the org schema that owns the table (migration 193),
        # so the name must be qualified the same way it was created.
        schema = schema_of(await self._get_physical_name(table_id))
        out = dict(data)
        for field_id, name, cfg in seq_fields:
            # Don't override a value the caller explicitly supplied — useful
            # for imports / migrations that need to preserve historical IDs.
            existing = out.get(name)
            if existing is not None and str(existing).strip() != "":
                continue
            try:
                n = await prov.next_sequence_value(field_id, schema=schema)
            except Exception:
                # If the sequence doesn't exist (e.g. legacy data from before
                # provisioning), skip silently rather than failing the insert.
                continue
            prefix = str(cfg.get("prefix", "") or "")
            out[name] = f"{prefix}{n}"
        return out

    @staticmethod
    def _is_empty(value: object) -> bool:
        """Empty for required-field purposes: None, '', or whitespace-only string."""
        if value is None:
            return True
        if isinstance(value, str) and value.strip() == "":
            return True
        return False

    # ── Create/update fill stage ────────────────────────────────────────
    #
    # One place decides what a new row gets before it's typed and validated:
    #
    #   caller's explicit values  >  default rules  >  Field.default_value
    #   then sequences, then reference auto-fill (lookup / user → other columns)
    #
    # Everything here works on raw (form-shaped) values; `_coerce_for_db` runs
    # afterwards so a defaulted "{{today}}" lands in a date column as a date.

    def _app_scoped(self, query, rule_model):
        """Limit a rules query to the acting app's rules.

        Rules are authored in an app; the table they target is shared by every
        app in the org. Without this a rule written in app A would fire on (or
        block) writes made through app B. No acting app → no rules at all.
        """
        if self.acting_app_id:
            return query.where(rule_model.app_id == self.acting_app_id)
        from sqlalchemy import false
        return query.where(false())

    async def _memo(self, key: tuple, factory):
        """Cache table metadata for the life of a bulk import (`_fill_memo` set);
        a no-op for single-row writes so schema edits are seen immediately."""
        memo = getattr(self, "_fill_memo", None)
        if memo is None:
            return await factory()
        if key not in memo:
            memo[key] = await factory()
        return memo[key]

    async def _full_actor(self, actor: ActorContext | None) -> ActorContext | None:
        """`actor` with name/email loaded — only read when a template needs them."""
        if actor is None or actor.is_loaded:
            return actor
        cache = getattr(self, "_actor_cache", None)
        if cache is None:
            cache = self._actor_cache = {}
        if actor.id not in cache:
            loaded = await load_actor(self.db, actor.id, via=actor.via)
            cache[actor.id] = loaded
        return cache[actor.id]

    async def _resolve_token(
        self, template: object, *, actor: ActorContext | None, record: dict | None = None,
    ) -> object:
        if needs_user_profile(template):
            actor = await self._full_actor(actor)
        return resolve_template(template, actor=actor, record=record)

    async def build_insert_values(
        self,
        table_id: str,
        data: dict,
        *,
        actor: ActorContext | None = None,
        strip_readonly: bool = False,
        form_id: str | None = None,
    ) -> dict:
        """Normalise `data` and fill every default a new row should get.

        Public so the form submit path can check required fields against the
        filled row (a required "Owner" defaulted to the logged-in user must
        not be reported missing), then hand the result to
        ``create_record(..., prefilled=True)``.
        """
        data = {k.lower(): v for k, v in data.items()}
        if strip_readonly:
            readonly = await self._get_readonly_field_names(table_id)
            if readonly:
                data = {k: v for k, v in data.items() if k not in readonly}
        return await self._fill_insert_values(table_id, data, actor=actor, form_id=form_id)

    async def _fill_insert_values(
        self, table_id: str, data: dict, *, actor: ActorContext | None, form_id: str | None,
    ) -> dict:
        explicit = {k for k, v in data.items() if not self._is_empty(v)}
        out = dict(data)

        # Field defaults are the weakest source: resolve them now (rule
        # conditions may read them) but only apply after rules have had a go.
        fallbacks: dict[str, object] = {}
        field_defaults = await self._memo(
            ("field_defaults", table_id), lambda: self._get_field_defaults(table_id),
        )
        for name, _ftype, raw in field_defaults:
            col = name.lower()
            if not self._is_empty(out.get(col)):
                continue
            value = await self._resolve_token(raw, actor=actor, record=out)
            if value is not None:
                fallbacks[col] = value

        out = await self._apply_rule_defaults(
            table_id, out, actor=actor, operation="create", form_id=form_id,
            context_extra=fallbacks,
        )
        for col, value in fallbacks.items():
            if self._is_empty(out.get(col)):
                out[col] = value

        out = await self._apply_sequence_values(table_id, out)
        return await self._apply_reference_auto_fill(table_id, out, explicit=explicit, actor=actor)

    async def _has_insert_fill(self, table_id: str) -> bool:
        """Cheap check: does this table have anything for the fill stage to do?"""
        row = (await self.db.execute(
            text(
                "SELECT 1 FROM fields WHERE table_id = :tid AND ("
                "(default_value IS NOT NULL AND default_value != '') "
                "OR auto_populate IS NOT NULL OR field_type = 'sequence') LIMIT 1"
            ),
            {"tid": table_id},
        )).first()
        if row:
            return True
        return bool(await self._memo(
            ("default_rules", table_id, "create", None),
            lambda: self._collect_default_rules(table_id, "create", None),
        ))

    async def _collect_default_rules(
        self, table_id: str, operation: str, form_id: str | None = None,
    ) -> list[tuple[object, str | None, str]]:
        """Default-kind rules that apply to a write on `table_id`.

        Rules belong to an app (tables are shared across the org's apps), so
        only rules of the acting app (`self.acting_app_id`) are considered;
        a write with no app context (system/background) applies none — field
        defaults, which belong to the table, still apply everywhere.

        Returns ``[(rule, bound_column | None, scope)]``. A rule applies when:
          - it has an enabled binding whose ``fire_on`` is ``always`` or this
            operation, at table scope, at a grid column *of this table*, or —
            only for form submits — at a field of this form; or
          - it has no bindings at all and ``rule.table_id`` is this table
            (create only). That is how the Rules page and the AI builder
            create "default for this table" rules, and they used to fire on
            form submits only.
        """
        from sqlalchemy import and_, or_
        from app.models.form import FormField
        from app.models.rule import Rule, RuleBinding

        rows = (await self.db.execute(
            text("SELECT id, name FROM fields WHERE table_id = :tid"), {"tid": table_id},
        )).fetchall()
        if not rows:
            return []
        name_by_id = {r.id: r.name.lower() for r in rows}
        id_by_name = {r.name.lower(): r.id for r in rows}

        scopes = [
            and_(RuleBinding.scope == "table", RuleBinding.scope_id == table_id),
            and_(
                RuleBinding.scope == "grid_column",
                RuleBinding.scope_id.in_(list(name_by_id) + list(id_by_name)),
            ),
        ]
        ff_col: dict[str, str] = {}
        if form_id:
            ff_rows = (await self.db.execute(
                select(FormField.id, FormField.field_id).where(FormField.form_id == form_id)
            )).all()
            ff_col = {ff_id: name_by_id[fid] for ff_id, fid in ff_rows if fid in name_by_id}
            if ff_col:
                scopes.append(and_(RuleBinding.scope == "form_field", RuleBinding.scope_id.in_(list(ff_col))))

        bound_q = (
            select(RuleBinding, Rule)
            .join(Rule, Rule.id == RuleBinding.rule_id)
            .where(Rule.kind == "default", or_(*scopes))
            .order_by(RuleBinding.sort_order, RuleBinding.created_at)
        )
        bound = (await self.db.execute(self._app_scoped(bound_q, Rule))).all()

        out: list[tuple[object, str | None, str]] = []
        seen: set[tuple[str, str | None]] = set()
        for binding, rule in bound:
            if binding.disabled or (binding.fire_on or "always") not in ("always", operation):
                continue
            if binding.scope == "table":
                col = None
            elif binding.scope == "grid_column":
                # Column-name scope_ids are shared by every table with that
                # column; only honour the binding for the rule's own table.
                if rule.table_id and rule.table_id != table_id:
                    continue
                sid = binding.scope_id
                col = name_by_id.get(sid) or (sid.lower() if sid.lower() in id_by_name else None)
            else:
                col = ff_col.get(binding.scope_id)
            key = (rule.id, col)
            if key in seen:
                continue
            seen.add(key)
            out.append((rule, col, binding.scope))

        if operation == "create":
            has_binding = select(RuleBinding.id).where(RuleBinding.rule_id == Rule.id).exists()
            unbound_q = (
                select(Rule)
                .where(Rule.kind == "default", Rule.table_id == table_id, ~has_binding)
                .order_by(Rule.created_at)
            )
            unbound = (await self.db.execute(self._app_scoped(unbound_q, Rule))).scalars().all()
            for rule in unbound:
                out.append((rule, None, "table"))
        return out

    async def _apply_rule_defaults(
        self,
        table_id: str,
        data: dict,
        *,
        actor: ActorContext | None,
        operation: str,
        form_id: str | None = None,
        record_id: str | None = None,
        context_extra: dict | None = None,
    ) -> dict:
        """Write default-rule values into empty columns of `data`.

        Create: fills any empty column the rule targets.
        Update: column-bound rules fill only columns in the payload that are
        empty; table-level rules fill columns empty in the stored row — the
        same "set if not already set" contract the evaluators had.
        """
        rules = await self._memo(
            ("default_rules", table_id, operation, form_id),
            lambda: self._collect_default_rules(table_id, operation, form_id),
        )
        if not rules:
            return data
        from app.services.rule_service import RuleService

        async def _columns() -> dict[str, str]:
            rows = (await self.db.execute(
                text("SELECT id, name FROM fields WHERE table_id = :tid"), {"tid": table_id},
            )).fetchall()
            return {r.id: r.name.lower() for r in rows}

        name_by_id = await self._memo(("field_ids", table_id), _columns)
        columns = set(name_by_id.values())

        out = dict(data)
        full_row: dict = {}
        if record_id:
            existing = await self.get_record(table_id, record_id)
            if isinstance(existing, dict):
                full_row.update({k: v for k, v in existing.items() if not k.startswith("_")})
        full_row.update(context_extra or {})
        full_row.update(out)
        when_ctx = await RuleService(self.db)._augment_row_with_field_ids(table_id, full_row)
        is_create = operation == "create"

        def _may_fill(col: str, scope: str) -> bool:
            if col not in columns:
                return False
            if is_create:
                return self._is_empty(out.get(col))
            if scope == "table":
                return self._is_empty(full_row.get(col))
            return col in out and self._is_empty(out.get(col))

        for rule, bound_col, scope in rules:
            cond = getattr(rule, "condition_json", None)
            if isinstance(cond, dict) and cond and not _evaluate_condition_tree(cond, when_ctx):
                continue
            multi = getattr(rule, "default_set_json", None)
            if isinstance(multi, list) and multi:
                targets = [
                    (name_by_id.get(str(e.get("field") or "")) or str(e.get("field") or "").lower(),
                     e.get("value"))
                    for e in multi if isinstance(e, dict)
                ]
            elif rule.default_value_template and bound_col:
                targets = [(bound_col, rule.default_value_template)]
            else:
                continue
            for col, template in targets:
                if not col or not _may_fill(col, scope):
                    continue
                value = await self._resolve_token(template, actor=actor, record=full_row)
                if value is None:
                    continue
                out[col] = value
                full_row[col] = value
                logger.info(
                    "rule_default.applied", rule_id=rule.id, column=col,
                    scope=scope, operation=operation,
                )
        return out

    async def _apply_lookup_auto_populate(self, table_id: str, data: dict) -> dict:
        """Back-compat alias — see `_apply_reference_auto_fill`."""
        return await self._apply_reference_auto_fill(table_id, data)

    async def _apply_reference_auto_fill(
        self,
        table_id: str,
        data: dict,
        *,
        explicit: set[str] | None = None,
        actor: ActorContext | None = None,
    ) -> dict:
        """Copy attributes of what a link column points at into other columns.

        See `app.services.link_service` for the model. For each link column in
        `data` with "also fill" entries (`Field.auto_populate`):
          - user   → the user's id / full_name / email (org members only)
          - lookup → the picked option's value / label / extra
          - table  → a column of the linked record (as the actor may see it:
                     their row filter and hidden columns on that table apply)

        Snapshot semantics: a target is only filled when the caller didn't
        send a value for it, so explicit input is never overwritten.
        """
        from app.services.link_service import fill_entries, link_from_row

        async def _rows() -> list:
            result = await self.db.execute(
                text(
                    "SELECT name, field_type, formula, related_table_id, link_config, auto_populate "
                    "FROM fields WHERE table_id = :tid AND auto_populate IS NOT NULL"
                ),
                {"tid": table_id},
            )
            return list(result.fetchall())

        rows = await self._memo(("auto_fill", table_id), _rows)
        if not rows:
            return data

        out = dict(data)
        explicit = explicit if explicit is not None else {
            k for k, v in data.items() if not self._is_empty(v)
        }

        def _can_fill(tgt: str) -> bool:
            return tgt not in explicit and self._is_empty(out.get(tgt))

        user_specs: list[tuple[str, list[dict]]] = []
        lookup_specs: list[tuple[str, str, list[dict]]] = []
        table_specs: list[tuple[str, str, list[dict]]] = []
        for row in rows:
            link = link_from_row(row)
            entries = fill_entries(link, row.auto_populate)
            if not entries:
                continue
            col = row.name.lower()
            if self._is_empty(out.get(col)):
                continue
            if link.kind == "user":
                user_specs.append((col, entries))
            elif link.kind == "lookup":
                lookup_specs.append((col, link.target_id, entries))
            else:
                table_specs.append((col, link.target_id, entries))

        if lookup_specs:
            from app.models.lookup import Lookup as LookupModel
            from app.services.lookup_service import LookupService
            lookup_svc = LookupService(self.db)
            for field_name, lookup_id, entries in lookup_specs:
                value = out.get(field_name)
                lookup = (
                    await self.db.execute(select(LookupModel).where(LookupModel.id == lookup_id))
                ).scalar_one_or_none()
                if not lookup:
                    continue
                try:
                    options = await self._memo(
                        ("lookup_options", lookup_id),
                        lambda lk=lookup: lookup_svc.resolve(lk, app_id=self.acting_app_id),
                    )
                except Exception:
                    continue
                match = next((o for o in options if o.value == str(value)), None)
                if not match:
                    continue
                for entry in entries:
                    src = entry.get("source_column")
                    tgt = (entry.get("target_field_name") or "").lower()
                    if not tgt or not _can_fill(tgt):
                        continue
                    # `value` and `label` live on the option directly; everything
                    # else is keyed inside `extras`.
                    if src == "value":
                        out[tgt] = match.value
                    elif src == "label":
                        out[tgt] = match.label
                    elif src in match.extras:
                        out[tgt] = match.extras[src]

        if user_specs:
            wanted = {str(out[col]).strip() for col, _ in user_specs}
            profiles = await self._load_org_member_profiles(table_id, wanted, actor=actor)
            for col, entries in user_specs:
                profile = profiles.get(str(out.get(col)).strip())
                if not profile:
                    continue
                for entry in entries:
                    src = (entry.get("source_column") or "").lower()
                    tgt = (entry.get("target_field_name") or "").lower()
                    if not tgt or tgt == col or not _can_fill(tgt):
                        continue
                    if src in ("full_name", "name"):
                        value = (profile.get("full_name") or "").strip() or profile.get("email")
                    elif src == "email":
                        value = profile.get("email")
                    elif src == "id":
                        value = profile.get("id")
                    else:
                        continue
                    if value:
                        out[tgt] = value

        for col, linked_table_id, entries in table_specs:
            linked = await self._load_linked_record(linked_table_id, str(out.get(col)).strip(), actor=actor)
            if not linked:
                continue
            for entry in entries:
                src = (entry.get("source_column") or "").lower()
                tgt = (entry.get("target_field_name") or "").lower()
                if not tgt or tgt == col or not _can_fill(tgt) or src not in linked:
                    continue
                value = linked[src]
                if value is not None and value != "":
                    out[tgt] = value
        return out

    async def _load_linked_record(
        self, linked_table_id: str, record_id: str, *, actor: ActorContext | None,
    ) -> dict | None:
        """The linked record a table-link column points at, as the actor may see it.

        Interactive writes (a user in an app) honour that user's row filter and
        hidden columns on the linked table, so a fill can't copy data the user
        couldn't read. System writes see the row as stored.
        """
        if not record_id:
            return None
        try:
            phys = await self._get_physical_name(linked_table_id)
        except NotFoundError:
            return None
        where = "id = :_rid"
        params: dict = {"_rid": record_id}
        hidden: set[str] = set()
        if actor is not None and actor.via == "user" and actor.id and self.acting_app_id:
            from app.services.permission_service import PermissionService
            perm = PermissionService(self.db)
            rls = await perm.build_rls_where(actor.id, self.acting_app_id, linked_table_id)
            if rls:
                where += f" AND {rls[0]}"
                params.update(rls[1])
            hidden = set(await perm.build_hidden_columns(actor.id, self.acting_app_id, linked_table_id))
        # `id` is VARCHAR(36) on every physical table, so any string compares
        # safely — no statement error to poison the transaction.
        row = (await (await self._data_db(linked_table_id)).execute(
            text(f"SELECT * FROM {phys} WHERE {where} LIMIT 1"), params,
        )).mappings().first()
        if not row:
            return None
        return {k.lower(): v for k, v in row.items() if k not in hidden}

    async def _load_org_member_profiles(
        self, table_id: str, user_ids: set[str], *, actor: ActorContext | None = None,
    ) -> dict[str, dict]:
        """``{user_id: {id, email, full_name}}`` for ids that belong to the table's org.

        "Belongs" = the acting user themself, a member of the org, or a member
        of any app in the org (app-only invitees). Anyone else is skipped, so
        auto-fill can't be used to read the email of an arbitrary user id.
        """
        if not user_ids:
            return {}
        from sqlalchemy import or_
        from app.models.app import App
        from app.models.app_membership import AppMembership
        from app.models.org import OrgMembership
        from app.models.user import User

        out: dict[str, dict] = {}
        remaining = set(user_ids)
        if actor is not None and actor.id in remaining:
            full = await self._full_actor(actor)
            out[actor.id] = {"id": actor.id, "email": full.email, "full_name": full.full_name}
            remaining.discard(actor.id)
        if not remaining:
            return out

        table = await self._get_table(table_id)
        in_org = select(OrgMembership.user_id).where(OrgMembership.org_id == table.org_id)
        in_org_app = (
            select(AppMembership.user_id)
            .join(App, App.id == AppMembership.app_id)
            .where(App.org_id == table.org_id)
        )
        rows = (await self.db.execute(
            select(User.id, User.email, User.full_name).where(
                User.id.in_(list(remaining)),
                or_(User.id.in_(in_org), User.id.in_(in_org_app)),
            )
        )).all()
        for uid, email, full_name in rows:
            out[str(uid)] = {"id": str(uid), "email": email, "full_name": full_name}
        return out

    async def _get_physical_columns(self, phys: str, table_id: str) -> set[str]:
        """Return the set of column names that actually exist in the physical table.

        The catalog is read from the org's SHARD but memoized on the CONTROL
        session, deliberately: every DDL path invalidates through
        `invalidate_catalog_cache(self.db, ...)` on the control session
        (provisioning_service). Moving the memo onto the data
        session would leave those invalidations pointing at the wrong dict and
        bring back exactly the DDL-staleness bug this cache is fenced against.
        """
        from app.db.inspect_utils import catalog_memo
        return await catalog_memo(
            self.db, "phys_cols", phys,
            lambda: self._get_physical_columns_uncached(phys, table_id),
        )

    async def _get_physical_columns_uncached(self, phys: str, table_id: str) -> set[str]:
        # `phys` may be schema-qualified (`app_xxx.customers`); the rest of this
        # service interpolates it unquoted because the naming helpers restrict
        # identifiers to `[a-z0-9_]`. Wrapping it in `"..."` would make Postgres
        # treat the whole `schema.table` as one identifier and fail.
        result = await (await self._data_db(table_id)).execute(
            text(f"SELECT * FROM {phys} LIMIT 0")
        )
        return set(result.keys())

    async def _get_physical_column_types(self, phys: str, table_id: str) -> dict[str, str]:
        """Return {column_name: pg_data_type} read from information_schema.
        This is the source of truth for coercion — metadata `field_type` in
        the `fields` table can drift (e.g. an import sets metadata 'text' but
        provisions a FLOAT column), and asyncpg cares about the physical
        column, not the metadata.

        Read on the shard, memoized on the control session — see
        `_get_physical_columns` for why the two are split."""
        from app.db.inspect_utils import catalog_memo
        return await catalog_memo(
            self.db, "phys_col_types", phys,
            lambda: self._get_physical_column_types_uncached(phys, table_id),
        )

    async def _get_physical_column_types_uncached(self, phys: str, table_id: str) -> dict[str, str]:
        if "." in phys:
            schema, table = phys.split(".", 1)
        else:
            schema, table = "public", phys
        # information_schema is per-database, so this must run where the
        # physical table lives, not on the control DB.
        result = await (await self._data_db(table_id)).execute(
            text(
                "SELECT column_name, data_type FROM information_schema.columns "
                "WHERE table_schema = :s AND table_name = :t"
            ),
            {"s": schema, "t": table},
        )
        return {row[0]: row[1] for row in result.fetchall()}

    async def _get_writable_field_names(self, table_id: str) -> set[str]:
        """Return set of writable (non-formula, non-system) field names from metadata."""
        result = await self.db.execute(
            text("SELECT name FROM fields WHERE table_id = :tid AND field_type != 'formula' AND is_system = false"),
            {"tid": table_id},
        )
        return {row[0] for row in result.fetchall()}

    @staticmethod
    def _coerce_value(val: object, ft: str) -> object:
        """Coerce a value from a form/API string to the Python type asyncpg expects."""
        from datetime import date, datetime
        if val is None or val == "":
            return None
        # Blob-backed attachments (file/svg) store an opaque `pikeblob:{id}` ref.
        # Pass it through untouched on every write path — never run svg/file
        # normalization on a reference. The bytes live in blob storage.
        from app.services.storage.refs import is_blob_ref
        if is_blob_ref(val):
            return val
        if ft in ("number", "decimal", "currency", "float", "real"):
            try:
                result = float(val)  # type: ignore[arg-type]
            except (ValueError, TypeError):
                return None
            if ft == "currency" and result < 0:
                from app.core.errors import ValidationError as _VE
                raise _VE("Currency values cannot be negative.")
            return result
        if ft in ("integer", "int"):
            try:
                return int(float(str(val)))
            except (ValueError, TypeError):
                return None
        if ft in ("boolean", "checkbox"):
            if isinstance(val, bool):
                return val
            return str(val).lower() in ("true", "1", "yes", "on")
        if ft == "date":
            if isinstance(val, date):
                return val
            try:
                return datetime.strptime(str(val).strip(), "%Y-%m-%d").date()
            except (ValueError, TypeError):
                try:
                    return datetime.strptime(str(val).strip(), "%m/%d/%Y").date()
                except (ValueError, TypeError):
                    return None
        if ft in ("datetime", "timestamp"):
            if isinstance(val, datetime):
                return val
            try:
                return datetime.fromisoformat(str(val).strip())
            except (ValueError, TypeError):
                return None
        if ft == "time":
            return _parse_time(val)
        if ft == "email":
            import re as _re
            s = str(val).strip()
            if not _re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", s):
                raise ValidationError(
                    f"'{s}' is not a valid email address.",
                )
            return s
        if ft == "svg":
            # Strict invariant: svg columns store only `<svg>…</svg>`.
            # Raster data URIs, legacy sidecars, and http URLs all get
            # converted here so every write path (agent, workflow, REST,
            # bulk import) produces a uniform column value.
            return normalize_svg_value(val)
        return val  # text, url, relation UUIDs, etc. — pass through as-is

    @staticmethod
    def _coerce_by_pg_type(val: object, pg_type: str | None) -> object:
        """Coerce using the *physical* Postgres column type (from
        information_schema). Used as the source of truth so a drifted
        metadata field_type (e.g. metadata says 'text' but column is FLOAT)
        cannot send asyncpg a value it will reject."""
        from datetime import date, datetime
        if val is None or val == "":
            return None
        if pg_type is None:
            return val
        if pg_type in ("double precision", "real", "numeric"):
            try:
                return float(val)  # type: ignore[arg-type]
            except (ValueError, TypeError):
                return None
        if pg_type in ("integer", "bigint", "smallint"):
            try:
                return int(float(str(val)))
            except (ValueError, TypeError):
                return None
        if pg_type == "boolean":
            if isinstance(val, bool):
                return val
            return str(val).lower() in ("true", "1", "yes", "on")
        if pg_type == "date":
            if isinstance(val, date) and not isinstance(val, datetime):
                return val
            try:
                return datetime.strptime(str(val).strip(), "%Y-%m-%d").date()
            except (ValueError, TypeError):
                try:
                    return datetime.strptime(str(val).strip(), "%m/%d/%Y").date()
                except (ValueError, TypeError):
                    return None
        if pg_type in ("timestamp without time zone", "timestamp with time zone"):
            if isinstance(val, datetime):
                return val
            try:
                return datetime.fromisoformat(str(val).strip())
            except (ValueError, TypeError):
                return None
        if pg_type in ("time without time zone", "time with time zone"):
            return _parse_time(val)
        return val  # character varying / text / uuid stored as varchar — passthrough

    async def _coerce_for_db(self, table_id: str, data: dict) -> dict:
        """Coerce all values in data to the Python types asyncpg expects for
        the *physical* columns. Reads types from information_schema so we
        survive metadata/physical drift (e.g. import that left field_type
        as 'text' on a numeric column)."""
        phys = await self._get_physical_name(table_id)
        col_types = await self._get_physical_column_types(phys, table_id)
        return {k: self._coerce_by_pg_type(v, col_types.get(k)) for k, v in data.items()}

    async def _get_app_and_org(self, table_id: str) -> tuple[str | None, str]:
        """(acting app for audit, org) for this table.

        The org comes straight off the table now that tables are org-scoped; the
        app is whatever the caller said it was acting as, or None. See
        `__init__` for why None rather than a guess.
        """
        table = await self._get_table(table_id)
        return self.acting_app_id, table.org_id

    async def _link_attachments(self, table_id: str, data: dict, record_id: str | None = None) -> None:
        """Stamp table_id (and owning record_id) on `pikeblob:`-referenced attachments.

        Uploads mint an attachment row and return a `pikeblob:{id}` ref BEFORE any
        record exists, so the attachment→table/record link can only be established
        here, when the ref is written into a cell. This is what lets the file
        endpoints enforce table-level AND per-row (RLS) access instead of a coarse
        app-wide check. Best-effort: never blocks the write.
        """
        from app.services.storage.refs import parse_blob_ref
        from app.repositories.attachment_repo import AttachmentRepository

        ids = [
            aid for v in data.values()
            if isinstance(v, str) and (aid := parse_blob_ref(v)) is not None
        ]
        if not ids:
            return
        try:
            # The repo validates each id's own app against the table's org, so
            # a shared-table file uploaded under any app in that org links
            # correctly. record_id is first-link-wins.
            await AttachmentRepository(self.db).link_to_table(ids, table_id, record_id)
        except Exception:
            # Linking is a best-effort security refinement — an attachment that
            # fails to link just stays app-scoped (its prior behavior), never a
            # hard failure of the record write.
            logger.warning("attachment_link_failed", table_id=table_id, count=len(ids))

    # ── Record names & children (record pages, breadcrumbs, link labels) ──

    _TITLE_TYPES = (
        "text", "email", "url", "phone", "textarea", "string", "varchar",
        "long_text", "rich_text", "select", "sequence", "lookup",
    )
    _TITLE_NAMES = ("name", "title", "full_name", "label", "subject", "code", "number")

    async def title_column(self, table_id: str) -> str | None:
        """The column that names a record: the table's chosen title column,
        else a column called name/title/…, else the first text-like column."""
        table = await self._get_table(table_id)
        rows = (await self.db.execute(
            text(
                "SELECT name, field_type FROM fields WHERE table_id = :tid "
                "AND COALESCE(is_system, false) = false AND COALESCE(is_primary_key, false) = false "
                "ORDER BY display_order, name"
            ),
            {"tid": table_id},
        )).fetchall()
        names = [r.name.lower() for r in rows]
        chosen = (getattr(table, "display_field", None) or "").lower()
        if chosen and chosen in names:
            return chosen
        texty = [r.name.lower() for r in rows if r.field_type in self._TITLE_TYPES]
        for preferred in self._TITLE_NAMES:
            if preferred in texty:
                return preferred
        return texty[0] if texty else None

    async def record_labels(
        self,
        table_id: str,
        ids: list[str],
        *,
        rls_where: tuple[str, dict] | None = None,
        hidden: set[str] | None = None,
        field: str | None = None,
    ) -> dict[str, str]:
        """``{id: label}`` for the given record ids, by `field` (a link's
        display column) or the table's title column — as the caller may see
        them (row filter applied; a hidden column yields the short id). Ids
        that don't resolve are omitted."""
        ids = [str(i) for i in dict.fromkeys(ids) if i][:500]
        if not ids:
            return {}
        col = None
        if field:
            # The column name that reaches the SQL comes from the table's own
            # catalogue — the request only selects which catalogue entry.
            phys_cols = await self._get_physical_columns(await self._get_physical_name(table_id), table_id)
            by_lower = {str(c).lower(): str(c) for c in phys_cols}
            col = by_lower.get(field.strip().lower())
        col = col or await self.title_column(table_id)
        if not col or (hidden and col in hidden):
            col = None
        phys = await self._get_physical_name(table_id)
        params: dict = {f"i{n}": v for n, v in enumerate(ids)}
        where = f"id IN ({', '.join(f':i{n}' for n in range(len(ids)))})"
        if rls_where:
            where += f" AND {rls_where[0]}"
            params.update(rls_where[1])
        select_col = f', "{col}" AS _label' if col else ""
        rows = (await (await self._data_db(table_id)).execute(
            text(f"SELECT id{select_col} FROM {phys} WHERE {where}"), params,
        )).mappings().all()
        out: dict[str, str] = {}
        for r in rows:
            label = r.get("_label") if col else None
            out[str(r["id"])] = str(label) if label not in (None, "") else str(r["id"])[:8]
        return out

    async def child_links(self, table_id: str) -> list[dict]:
        """Every column (in any table of the org) that links to this table —
        each one is a "child" list on this table's record page.

        Covers real foreign keys (`related_table_id`) and text/uuid link
        columns (`link_config.table_id`), so the record page needs no
        separate relationship setup."""
        from app.models.field import Field
        from app.models.table import Table

        table = await self._get_table(table_id)
        rows = (await self.db.execute(
            select(Field, Table)
            .join(Table, Table.id == Field.table_id)
            .where(Table.org_id == table.org_id)
            .order_by(Table.name, Field.display_order)
        )).all()
        out: list[dict] = []
        for field, child in rows:
            cfg = field.link_config if isinstance(field.link_config, dict) else {}
            links_here = field.related_table_id == table_id or (
                not field.related_table_id and cfg.get("kind") == "table" and cfg.get("table_id") == table_id
            )
            if not links_here or field.is_system:
                continue
            out.append({
                "table_id": child.id,
                "table_name": child.name,
                "display_name": child.display_name or child.name,
                "fk_column": field.name.lower(),
                "field_id": field.id,
                "label": field.label or field.name,
            })
        return out

    async def count_children(
        self, child_table_id: str, fk_column: str, record_id: str,
        rls_where: tuple[str, dict] | None = None,
    ) -> int:
        phys = await self._get_physical_name(child_table_id)
        cols = await self._get_physical_columns(phys, child_table_id)
        if fk_column not in cols:
            return 0
        where = f'"{fk_column}" = :_rid'
        params: dict = {"_rid": record_id}
        if rls_where:
            where += f" AND {rls_where[0]}"
            params.update(rls_where[1])
        return int((await (await self._data_db(child_table_id)).execute(
            text(f"SELECT COUNT(*) FROM {phys} WHERE {where}"), params,
        )).scalar_one())

    async def _refuse_delete_with_children(self, table_id: str, record_id: str) -> None:
        """Raise a clear 409 when child rows still reference this record through
        a foreign key (e.g. Stock Request Lines → Stock Request header)."""
        blockers: list[str] = []
        for link in await self.child_links(table_id):
            if link["table_id"] == table_id and link["fk_column"] == "id":
                continue
            # Only real FK columns block; link_config links have no constraint.
            fk_backed = (await self.db.execute(
                text("SELECT related_table_id FROM fields WHERE id = :fid"), {"fid": link["field_id"]},
            )).scalar_one_or_none() == table_id
            if not fk_backed:
                continue
            n = await self.count_children(link["table_id"], link["fk_column"], record_id)
            if n:
                blockers.append(f"{n} {link['display_name']} record{'s' if n != 1 else ''} (via {link['label']})")
        if blockers:
            table = await self._get_table(table_id)
            name = table.display_name or table.name
            raise ConflictError(
                f"Can't delete this {name}: " + "; ".join(blockers)
                + " still link to it. Delete or re-link those first."
            )

    async def is_row_visible(
        self, table_id: str, record_id: str, rls_where: tuple[str, dict] | None = None,
    ) -> bool:
        """True if `record_id` exists in the table AND satisfies the caller's
        row-level-security filter. `rls_where` is the (sql, params) fragment the
        route builds from the user's role (None ⇒ no row restriction). Used to
        gate per-row access to a record's attachments the same way the records
        query gates the row itself.
        """
        phys = await self._get_physical_name(table_id)
        params: dict = {"_rid": record_id}
        where = "id = :_rid"
        if rls_where:
            rls_sql, rls_params = rls_where
            where += f" AND {rls_sql}"
            params.update(rls_params)
        result = await (await self._data_db(table_id)).execute(
            text(f"SELECT 1 FROM {phys} WHERE {where} LIMIT 1"), params
        )
        return result.first() is not None

    async def list_records(
        self, table_id: str, offset: int = 0, limit: int = 25,
        filter_col: str | None = None, filter_val: str | None = None,
        search: str | None = None,
        sort_col: str | None = None, sort_dir: str = "asc",
        scope_chain: list[dict] | None = None,
        rls_where: tuple[str, dict] | None = None,
        lookup_matches: list[dict] | None = None,
        updated_since: str | None = None,
        filters: list[dict] | None = None,
        search_fields: list[str] | None = None,
    ) -> tuple[list[dict], int]:
        phys = await self._get_physical_name(table_id)
        filter_col = _validate_col(filter_col, "filter_col")
        sort_col = _validate_col(sort_col, "sort_col")
        order_dir = "DESC" if sort_dir.lower() == "desc" else "ASC"

        # ORDER BY — user-chosen column or default created_at desc
        if sort_col:
            order_clause = f'ORDER BY "{sort_col.lower()}" {order_dir}'
        else:
            order_clause = "ORDER BY created_at DESC"

        # Build WHERE conditions
        params: dict = {"limit": limit, "offset": offset}
        where_parts: list[str] = []

        active_search = search or filter_val  # both mean "LIKE search"

        if active_search and filter_col:
            # Search within a specific column. Cast: Postgres has no LIKE for
            # date / numeric / boolean, and this path is reached with any of
            # them (a grid column search, `query_table(filter_col=...)`).
            where_parts.append(f'CAST("{filter_col.lower()}" AS TEXT) ILIKE :fv')
            params["fv"] = f"%{active_search}%"
        elif active_search or lookup_matches:
            # Global search — LIKE across text columns + exact-value lookup matches
            all_or_conditions: list[str] = []
            if active_search:
                if search_fields:
                    # The caller names the columns (a form's record picker):
                    # any type, matched as text, but only real columns.
                    cols_result = await self.db.execute(
                        text("SELECT name FROM fields WHERE table_id = :tid AND lower(name) = ANY(:names)"),
                        {"tid": table_id, "names": [f.strip().lower() for f in search_fields if f and f.strip()]},
                    )
                else:
                    cols_result = await self.db.execute(
                        text("SELECT name FROM fields WHERE table_id = :tid AND field_type = ANY(:types)"),
                        {"tid": table_id, "types": list(_TEXT_TYPES)},
                    )
                text_cols = [c for c in (row[0].lower() for row in cols_result.fetchall())
                             if _validate_col(c, "search column")]
                if text_cols:
                    # Case-insensitive: "michael" finds "Michael Chen".
                    like_conds = " OR ".join([f'CAST("{c}" AS TEXT) ILIKE :fv' for c in text_cols])
                    all_or_conditions.append(f"({like_conds})")
                    params["fv"] = f"%{active_search}%"
            for i, lm in enumerate(lookup_matches or []):
                col = _validate_col(lm.get("col"), f"lm_col_{i}")
                values = [str(v) for v in lm.get("values", [])]
                if col and values:
                    pk = f"lm_{i}"
                    all_or_conditions.append(f'"{col.lower()}" = ANY(:{pk})')
                    params[pk] = values
            if all_or_conditions:
                where_parts.append(f"({' OR '.join(all_or_conditions)})")

        # Type-aware column filters from the grid's filter row. ANDed with
        # everything else — in particular they narrow the RLS predicate below
        # rather than replacing it.
        if filters:
            col_types = await self.db.execute(
                text("SELECT name, field_type FROM fields WHERE table_id = :tid"),
                {"tid": table_id},
            )
            field_types = {r[0].lower(): (r[1] or '') for r in col_types.fetchall()}
            try:
                where_parts.extend(_build_filter_conditions(filters, params, field_types))
            except ValueError as exc:
                # A rejected column name is a bad request, not a server fault.
                raise ValidationError(str(exc)) from exc

        if scope_chain:
            clause = _build_scope_subquery(scope_chain, params)
            if clause:
                where_parts.append(clause)

        if rls_where:
            rls_sql, rls_params = rls_where
            where_parts.append(rls_sql)
            params.update(rls_params)

        # Incremental sync: only rows touched since the client's last sync. Uses
        # updated_at, which is bumped on every write path (and defaults to
        # created_at on insert), so this catches both new and modified rows.
        if updated_since:
            where_parts.append("updated_at > :updated_since")
            params["updated_since"] = _parse_sync_watermark(updated_since)

        where_clause = f"WHERE {' AND '.join(where_parts)}" if where_parts else ""

        # The scope/RLS fragments above may reference related physical tables and
        # `jt_*` junctions, but only ever within this org's own schema — which is
        # why these stay single-session joins instead of cross-plane ones.
        data = await self._data_db(table_id)
        count_result = await data.execute(
            text(f"SELECT COUNT(*) FROM {phys} {where_clause}"), params
        )
        total = count_result.scalar_one()

        result = await data.execute(
            text(f"SELECT * FROM {phys} {where_clause} {order_clause} LIMIT :limit OFFSET :offset"),
            params,
        )
        rows = [dict(row._mapping) for row in result.fetchall()]
        formula_fields = await self._get_formula_fields(table_id)
        apply_formulas(rows, formula_fields)
        await self._apply_view_formulas(table_id, rows)
        return rows, total

    @staticmethod
    def _effective_actor(actor: ActorContext | None, actor_id: str | None) -> ActorContext | None:
        if actor is not None:
            return actor
        return ActorContext(id=actor_id) if actor_id else None

    async def create_record(
        self,
        table_id: str,
        data: dict,
        actor_id: str | None = None,
        *,
        actor: ActorContext | None = None,
        strip_readonly: bool | None = None,
        form_id: str | None = None,
        prefilled: bool = False,
    ) -> dict:
        """Insert a row.

        `actor` (or the legacy `actor_id`) is *who* is writing: it resolves
        ``{{current_user...}}`` tokens and stamps created_by/updated_by.
        `strip_readonly` is *what they may write*: read-only columns are dropped
        from interactive writes. It defaults to the old behaviour — strip when
        `actor_id` was given — so workflows/forms can pass an actor and still
        populate read-only columns by passing ``strip_readonly=False``.

        `prefilled=True` means the caller already ran `build_insert_values`
        (form submit) and defaults must not be applied twice.
        """
        await self._assert_writable(table_id, "add records to this table")
        if strip_readonly is None:
            strip_readonly = actor_id is not None or (
                actor is not None and actor.via == "user" and actor.id is not None
            )
        who = self._effective_actor(actor, actor_id)
        actor_id = who.id if who else None
        if prefilled:
            data = {k.lower(): v for k, v in data.items()}
            if strip_readonly:
                readonly = await self._get_readonly_field_names(table_id)
                if readonly:
                    data = {k: v for k, v in data.items() if k not in readonly}
        else:
            # Defaults (rule + field), sequences and reference auto-fill —
            # all before coercion so defaulted values get typed like input.
            data = await self.build_insert_values(
                table_id, data, actor=who, strip_readonly=strip_readonly, form_id=form_id,
            )
        data = await self._coerce_for_db(table_id, data)
        phys = await self._get_physical_name(table_id)
        formula_fields = await self._get_formula_fields(table_id)
        formula_names = {name for name, *_ in formula_fields}
        field_type_map = await self._get_field_type_map(table_id)
        record_id = str(uuid.uuid4())

        _system_audit = {"id", "created_at", "updated_at", "created_by", "created_on", "updated_by", "updated_on"}
        now = datetime.utcnow()
        extra: dict = {}
        if actor_id:
            extra["created_by"] = actor_id
            extra["updated_by"] = actor_id
        extra["created_on"] = now
        extra["updated_on"] = now

        phys_cols = await self._get_physical_columns(phys, table_id)
        user_cols = [k for k in data if k not in _system_audit and k not in formula_names and k in phys_cols]
        coerced_data: dict = {}
        for k in user_cols:
            try:
                coerced_data[k] = self._coerce_value(data[k], field_type_map[k]) if k in field_type_map else data[k]
            except ValidationError as exc:
                raise ValidationError(exc.message, field_errors={k: exc.message}) from exc

        # Validation rules bound to the grid columns being written, then
        # row-level / cross-field validations bound at scope='table'. Default
        # rules already ran in the fill stage above.
        await self._evaluate_column_rules(
            table_id, coerced_data, actor_id=actor_id, operation="create",
        )
        await self._evaluate_table_rules(
            table_id, coerced_data, record_id=None, actor_id=actor_id,
            operation="create",
        )
        # Enforce field-level is_required (separate from TableValidationRule).
        # Only block when the caller explicitly included a required field with
        # an empty/null value (they tried to clear it). Absent fields are
        # allowed — the DataGrid creates an empty stub row first, then the user
        # fills required cells; the update path (below) blocks clearing them
        # (PITAI-518).
        required_names = await self._get_required_field_names(table_id)
        missing = [
            n for n in required_names
            if n in coerced_data and self._is_empty(coerced_data.get(n))
        ]
        if missing:
            raise ValidationError(
                f"Missing required field(s): {', '.join(missing)}",
                field_errors={n: f"{n} is required" for n in missing},
            )

        await ValidationService(self.db).validate(
            table_id=table_id, trigger="create", data=coerced_data
        )

        columns = ["id"] + user_cols + list(extra.keys())
        values = [record_id] + [coerced_data[k] for k in user_cols] + list(extra.values())
        placeholders = ", ".join([f":p{i}" for i in range(len(columns))])
        col_list = ", ".join(f'"{c}"' for c in columns)
        params = {f"p{i}": v for i, v in enumerate(values)}

        data_session = await self._data_db(table_id)
        async with _as_conflict():
            await data_session.execute(
                text(f"INSERT INTO {phys} ({col_list}) VALUES ({placeholders})"),
                params,
            )
        # Link any referenced attachments to this table + row for access control.
        await self._link_attachments(table_id, coerced_data, record_id=record_id)
        # Data plane before control plane. The row and its attachment links are
        # both on the shard, so they commit together; a failure of the control
        # commit that follows leaves a record with no queued workflow, not a
        # workflow pointing at a record that was never written.
        await commit_data_sessions(self.db)
        await self.db.commit()

        result = await data_session.execute(
            text(f"SELECT * FROM {phys} WHERE id = :id"), {"id": record_id}
        )
        row = result.fetchone()
        record = dict(row._mapping) if row else {"id": record_id}
        apply_formulas([record], formula_fields)
        await self._apply_view_formulas(table_id, [record])

        await _enqueue_workflow(self.db, table_id=table_id, trigger_type="record_created", record=record)

        app_id, org_id = await self._get_app_and_org(table_id)
        await emit_event(
            db=self.db, org_id=org_id, event_category=EventCategory.DATA,
            event_type=EventType.RECORD_CREATED, actor_id=actor_id, app_id=app_id,
            resource_type="record", resource_id=str(record.get("id", "")),
            after={"table_id": table_id},
        )

        return record

    async def update_record(
        self,
        table_id: str,
        record_id: str,
        data: dict,
        actor_id: str | None = None,
        *,
        actor: ActorContext | None = None,
        strip_readonly: bool | None = None,
        form_id: str | None = None,
    ) -> dict:
        """Update a row. See `create_record` for `actor` vs `strip_readonly`."""
        await self._assert_writable(table_id, "edit records in this table")
        if strip_readonly is None:
            strip_readonly = actor_id is not None or (
                actor is not None and actor.via == "user" and actor.id is not None
            )
        who = self._effective_actor(actor, actor_id)
        actor_id = who.id if who else None
        data = {k.lower(): v for k, v in data.items()}
        # Strip read-only fields for interactive writes — workflows/imports
        # keep full access to populate computed/audit columns.
        if strip_readonly:
            readonly = await self._get_readonly_field_names(table_id)
            if readonly:
                data = {k: v for k, v in data.items() if k not in readonly}
        explicit = {k for k, v in data.items() if not self._is_empty(v)}
        # Default rules that fire on update ("set if not already set").
        if data:
            data = await self._apply_rule_defaults(
                table_id, data, actor=who, operation="update",
                form_id=form_id, record_id=record_id,
            )
        # Re-apply reference auto-fill (lookup / user) for any source column
        # changed in this update — e.g. a new assignee refreshes name/email.
        # Snapshot semantics: only fills targets the caller didn't send.
        data = await self._apply_reference_auto_fill(
            table_id, data, explicit=explicit, actor=who,
        )
        data = await self._coerce_for_db(table_id, data)
        phys = await self._get_physical_name(table_id)
        formula_fields = await self._get_formula_fields(table_id)
        formula_names = {name for name, *_ in formula_fields}
        field_type_map = await self._get_field_type_map(table_id)
        _readonly = {"id", "created_at", "updated_at", "created_by", "created_on", "updated_by", "updated_on"}
        phys_cols = await self._get_physical_columns(phys, table_id)
        data_session = await self._data_db(table_id)
        fields: dict = {}
        for k, v in data.items():
            if k in _readonly or k in formula_names or k not in phys_cols:
                continue
            try:
                fields[k] = self._coerce_value(v, field_type_map[k]) if k in field_type_map else v
            except ValidationError as exc:
                raise ValidationError(exc.message, field_errors={k: exc.message}) from exc

        # Evaluate rules bound to the grid columns being written (same path
        # as create — Phase C of the rules engine).
        await self._evaluate_column_rules(
            table_id, fields, actor_id=actor_id, operation="update",
            record_id=record_id,
        )
        # Row-level / cross-field validations — pass record_id so the
        # evaluator hydrates the full row from the existing record (the
        # caller may only be sending a partial update).
        await self._evaluate_table_rules(
            table_id, fields, record_id=record_id, actor_id=actor_id,
            operation="update",
        )

        # Snapshot before-state for workflow field-change detection
        before_result = await data_session.execute(text(f"SELECT * FROM {phys} WHERE id = :id"), {"id": record_id})
        before_row = before_result.fetchone()
        before_record = dict(before_row._mapping) if before_row else None
        # Auto-set updated_by / updated_on
        now = datetime.utcnow()
        fields["updated_on"] = now
        if actor_id:
            fields["updated_by"] = actor_id
        if not fields:
            result = await data_session.execute(
                text(f"SELECT * FROM {phys} WHERE id = :id"), {"id": record_id}
            )
            row = result.fetchone()
            if not row:
                raise NotFoundError(f"Record {record_id} not found")
            record = dict(row._mapping)
            apply_formulas([record], formula_fields)
            await self._apply_view_formulas(table_id, [record])
            return record

        # Enforce field-level is_required against the merged (current + incoming)
        # row. This catches required fields that were always blank (e.g. stub
        # rows created via POST {}) even when the caller's PATCH doesn't
        # mention them — the backend sees the full picture after merging.
        required_names = await self._get_required_field_names(table_id)
        if required_names:
            if before_record:
                merged = {**before_record, **fields}
                empty_required = [n for n in required_names if self._is_empty(merged.get(n))]
            else:
                # Row not found yet (shouldn't happen, but degrade gracefully).
                empty_required = [n for n in required_names if n in fields and self._is_empty(fields.get(n))]
            if empty_required:
                raise ValidationError(
                    f"Required field(s) must have a value: {', '.join(empty_required)}",
                    field_errors={n: f"{n} is required" for n in empty_required},
                )

        await ValidationService(self.db).validate(
            table_id=table_id, trigger="update", data=fields, record_id=record_id
        )

        set_clause = ", ".join([f'"{k}" = :upd_{k}' for k in fields])
        # Always bump updated_at so incremental/offline sync can pull only rows
        # changed since a given timestamp. The DB default only fires on INSERT;
        # without this, updated_at never advances after row creation.
        set_clause += ", updated_at = CURRENT_TIMESTAMP"
        params = {f"upd_{k}": v for k, v in fields.items()}
        params["_rid"] = record_id
        async with _as_conflict():
            await data_session.execute(
                text(f"UPDATE {phys} SET {set_clause} WHERE id = :_rid"), params
            )
        # Link any newly-referenced attachments to this table + row.
        await self._link_attachments(table_id, fields, record_id=record_id)
        # Data plane first — see create_record for the ordering rationale.
        await commit_data_sessions(self.db)
        await self.db.commit()

        result = await data_session.execute(
            text(f"SELECT * FROM {phys} WHERE id = :id"), {"id": record_id}
        )
        row = result.fetchone()
        if not row:
            raise NotFoundError(f"Record {record_id} not found")
        record = dict(row._mapping)
        apply_formulas([record], formula_fields)
        await self._apply_view_formulas(table_id, [record])

        await _enqueue_workflow(self.db, table_id=table_id, trigger_type="record_updated", record=record, before_record=before_record)

        app_id, org_id = await self._get_app_and_org(table_id)
        await emit_event(
            db=self.db, org_id=org_id, event_category=EventCategory.DATA,
            event_type=EventType.RECORD_UPDATED, actor_id=actor_id, app_id=app_id,
            resource_type="record", resource_id=record_id,
            after={"table_id": table_id, "fields": list(fields.keys())},
        )

        return record

    async def bulk_create_records(
        self,
        table_id: str,
        rows: list[dict],
        actor_id: str | None = None,
        upsert_key: str | None = None,
        *,
        actor: ActorContext | None = None,
        apply_defaults: bool = True,
    ) -> list[dict]:
        """Insert (or upsert) many rows.

        New rows go through the same fill stage as `create_record` — default
        rules, field defaults, sequences, lookup/user auto-fill — unless
        `apply_defaults=False` (e.g. restoring historical data verbatim).
        Updated rows keep the caller's values only.
        """
        await self._assert_writable(table_id, "add records to this table")
        who = self._effective_actor(actor, actor_id)
        actor_id = who.id if who else None
        self._fill_memo = {}
        try:
            return await self._bulk_create_records(
                table_id, rows, actor_id=actor_id, upsert_key=upsert_key,
                actor=who, apply_defaults=apply_defaults,
            )
        finally:
            self._fill_memo = None

    async def _bulk_create_records(
        self,
        table_id: str,
        rows: list[dict],
        *,
        actor_id: str | None,
        upsert_key: str | None,
        actor: ActorContext | None,
        apply_defaults: bool,
    ) -> list[dict]:
        rows = [{k.lower(): v for k, v in row.items()} for row in rows]
        table = await self._get_table(table_id)
        phys = table.physical_table_name
        formula_names = {name for name, *_ in await self._get_formula_fields(table_id)}
        known_fields = await self._get_writable_field_names(table_id)
        _system_audit = {"id", "created_at", "updated_at", "created_by", "created_on", "updated_by", "updated_on"}
        data_session = await self._data_db(table_id)

        if upsert_key:
            upsert_key = upsert_key.lower()

        # Auto-provision any CSV columns that don't exist as fields yet
        from app.repositories.field_repo import FieldRepository
        from app.services.provisioning_service import ProvisioningService
        from app.services.type_inference import coerce_value, infer_field_type
        field_repo = FieldRepository(self.db)
        provisioning = ProvisioningService(self.db)
        all_incoming_keys = {k for row in rows for k in row if k not in _system_audit and k not in formula_names}
        inferred_types: dict[str, str] = {}
        for col in sorted(all_incoming_keys - known_fields):
            col_values = [row.get(col) for row in rows]
            field_type = infer_field_type(col_values)
            inferred_types[col] = field_type
            await field_repo.create(table_id=table_id, name=col, field_type=field_type, display_order=0)
            await provisioning.add_column(phys, col, field_type)
            known_fields.add(col)

        # Coerce values for all typed columns: existing ones from the DB + newly provisioned ones
        existing_typed = await self.db.execute(
            text(
                "SELECT name, field_type FROM fields "
                "WHERE table_id = :tid AND field_type IN ('date', 'datetime', 'number', 'boolean')"
            ),
            {"tid": table_id},
        )
        all_typed: dict[str, str] = {row[0]: row[1] for row in existing_typed.fetchall()}
        all_typed.update(inferred_types)  # newly provisioned columns (not yet committed)
        if all_typed:
            rows = [
                {k: coerce_value(v, all_typed[k]) if k in all_typed and isinstance(v, str) else v for k, v in row.items()}
                for row in rows
            ]

        # Batch-lookup existing records by upsert key so we know which rows to UPDATE vs INSERT
        existing_by_key: dict[str, str] = {}
        if upsert_key and upsert_key in known_fields:
            key_values = [str(row[upsert_key]) for row in rows if row.get(upsert_key) is not None]
            if key_values:
                in_params = {f"k{i}": v for i, v in enumerate(key_values)}
                in_clause = ", ".join(f":k{i}" for i in range(len(key_values)))
                result = await data_session.execute(
                    text(f'SELECT id, "{upsert_key}" FROM {phys} WHERE "{upsert_key}" IN ({in_clause})'),
                    in_params,
                )
                for db_row in result.fetchall():
                    existing_by_key[str(db_row[1])] = str(db_row[0])

        now = datetime.utcnow()
        created = []
        fill = apply_defaults and await self._has_insert_fill(table_id)
        for data in rows:
            key_val = str(data[upsert_key]) if upsert_key and data.get(upsert_key) is not None else None
            existing_id = existing_by_key.get(key_val) if key_val else None

            if existing_id:
                # UPDATE the existing record
                fields = {
                    k: v for k, v in data.items()
                    if k not in _system_audit and k not in formula_names and k in known_fields
                }
                fields["updated_on"] = now
                if actor_id:
                    fields["updated_by"] = actor_id
                if fields:
                    keys = list(fields.keys())
                    set_clause = ", ".join([f'"{k}" = :p{i}' for i, k in enumerate(keys)])
                    set_clause += ", updated_at = CURRENT_TIMESTAMP"  # advance for incremental sync
                    params: dict = {f"p{i}": fields[k] for i, k in enumerate(keys)}
                    params["id"] = existing_id
                    await data_session.execute(text(f"UPDATE {phys} SET {set_clause} WHERE id = :id"), params)
                created.append({"id": existing_id, **{k: data[k] for k in data if k != "id"}})
            else:
                # INSERT a new record
                if fill:
                    filled = await self._fill_insert_values(table_id, data, actor=actor, form_id=None)
                    added = {k: v for k, v in filled.items() if k not in data or data[k] is not v}
                    if added:
                        data = {**data, **await self._coerce_for_db(table_id, added)}
                record_id = str(uuid.uuid4())
                extra: dict = {"created_on": now, "updated_on": now}
                if actor_id:
                    extra["created_by"] = actor_id
                    extra["updated_by"] = actor_id
                columns = ["id"] + [k for k in data if k not in _system_audit and k not in formula_names and k in known_fields] + list(extra.keys())
                values = [record_id] + [data[k] for k in columns[1:len(columns) - len(extra)]] + list(extra.values())
                placeholders = ", ".join([f":p{i}" for i in range(len(columns))])
                col_list = ", ".join(f'"{c}"' for c in columns)
                params = {f"p{i}": v for i, v in enumerate(values)}
                await data_session.execute(
                    text(f"INSERT INTO {phys} ({col_list}) VALUES ({placeholders})"),
                    params,
                )
                created.append({"id": record_id, **{k: data[k] for k in data if k != "id"}})

        # Link attachments referenced across every row in this batch, stamping
        # the resolved record id so per-row enforcement applies. `created`
        # carries each row's final id (existing on upsert, or the new uuid).
        for entry in created:
            await self._link_attachments(table_id, entry, record_id=entry.get("id"))

        # Data plane first — see create_record for the ordering rationale.
        await commit_data_sessions(self.db)
        await self.db.commit()
        app_id, org_id = await self._get_app_and_org(table_id)
        await emit_event(
            db=self.db, org_id=org_id, event_category=EventCategory.DATA,
            event_type=EventType.RECORDS_IMPORTED, actor_id=actor_id, app_id=app_id,
            resource_type="table", resource_id=table_id,
            after={"table_id": table_id, "count": len(created)},
        )
        return created

    async def _build_relation_label_maps(
        self, table_id: str
    ) -> dict[str, dict[str, str]]:
        """Return {col_name: {id: label}} for each relation field in the table."""
        rel_result = await self.db.execute(
            text(
                "SELECT name, related_table_id FROM fields "
                "WHERE table_id = :tid AND field_type = 'relation' AND related_table_id IS NOT NULL"
            ),
            {"tid": table_id},
        )
        relation_fields = rel_result.fetchall()
        maps: dict[str, dict[str, str]] = {}
        for col_name, related_table_id in relation_fields:
            phys = await self._get_physical_name(related_table_id)
            # Find first non-system text-like column in related table
            label_col_result = await self.db.execute(
                text(
                    "SELECT name FROM fields WHERE table_id = :tid "
                    "AND field_type IN ('text','email','url','phone','textarea','string','varchar','long_text','rich_text') "
                    "AND is_system = false ORDER BY display_order LIMIT 1"
                ),
                {"tid": related_table_id},
            )
            label_col_row = label_col_result.fetchone()
            if not label_col_row:
                continue
            label_col = label_col_row[0]
            id_label_result = await (await self._data_db(related_table_id)).execute(
                text(f'SELECT id, "{label_col}" FROM {phys}')
            )
            maps[col_name] = {str(r[0]): str(r[1]) if r[1] is not None else "" for r in id_label_result.fetchall()}
        return maps

    async def _build_relation_id_maps(
        self, table_id: str
    ) -> dict[str, dict[str, str]]:
        """Return {col_name: {label: id}} for each relation field — inverse of label maps."""
        label_maps = await self._build_relation_label_maps(table_id)
        return {col: {v: k for k, v in m.items()} for col, m in label_maps.items()}

    async def export_to_excel_bytes(
        self,
        table_id: str,
        columns: list[str] | None = None,
        hidden_columns: set[str] | None = None,
        rls_where: tuple[str, dict] | None = None,
    ) -> bytes:
        """Export the table to xlsx. When `columns` is given (the data grid's
        currently-visible columns, in display order), only those columns are
        exported, in that order — so the file matches what the grid shows
        (PITAI-302). Matching is case-insensitive; unknown names are ignored.
        `hidden_columns` strips field-security-hidden fields before export;
        `rls_where` limits the rows to the caller's row-security filter."""

        phys = await self._get_physical_name(table_id)
        where, params = (f"WHERE {rls_where[0]}", rls_where[1]) if rls_where else ("", {})
        result = await (await self._data_db(table_id)).execute(text(f"SELECT * FROM {phys} {where}"), params)
        rows = [dict(r._mapping) for r in result.fetchall()]

        # Get field order from schema
        schema_result = await self.db.execute(
            text("SELECT name FROM fields WHERE table_id = :tid AND field_type != 'formula' ORDER BY display_order"),
            {"tid": table_id},
        )
        schema_headers = [r[0] for r in schema_result.fetchall()]
        if columns:
            # Restrict to the requested (visible) columns, preserving their
            # order. Case-insensitive match against the schema's real names.
            by_lower = {h.lower(): h for h in schema_headers}
            allow = [by_lower[c.lower()] for c in columns if c.lower() in by_lower]
            if allow:
                schema_headers = allow
        if hidden_columns:
            schema_headers = [h for h in schema_headers if h not in hidden_columns]

        # Build id→label maps for relation fields
        label_maps = await self._build_relation_label_maps(table_id)

        wb = Workbook()
        ws = wb.active

        if rows:
            db_cols = list(rows[0].keys())
            ordered = schema_headers if schema_headers else db_cols
            # The fallback must still drop hidden columns — it used to export
            # every column whenever no schema header matched.
            headers = [h for h in ordered if h in db_cols] or [
                c for c in db_cols if c not in (hidden_columns or set())
            ]
            ws.append(headers)
            for row in rows:
                cell_values = []
                for h in headers:
                    val = row[h]
                    if val is None:
                        cell_values.append("")
                    elif h in label_maps:
                        cell_values.append(label_maps[h].get(str(val), str(val)))
                    else:
                        cell_values.append(str(val))
                ws.append(cell_values)
        else:
            ws.append(schema_headers if schema_headers else ["(no fields)"])

        buf = io.BytesIO()
        wb.save(buf)
        return buf.getvalue()

    async def bulk_upsert_records(
        self,
        table_id: str,
        rows: list[dict],
        unique_fields: list[str],
        actor_id: str | None = None,
    ) -> dict:
        """Insert or update records based on unique_fields match."""
        await self._assert_writable(table_id, "import records into this table")
        phys = await self._get_physical_name(table_id)
        formula_names = {name for name, *_ in await self._get_formula_fields(table_id)}
        _system_audit = {"id", "created_at", "updated_at", "created_by", "created_on", "updated_by", "updated_on"}
        now = datetime.utcnow()
        created_count = 0
        updated_count = 0
        # (row data, resolved record id) pairs for attachment linking after the loop.
        linked_rows: list[tuple[dict, str]] = []
        data_session = await self._data_db(table_id)

        for data in rows:
            existing_id: str | None = None

            if unique_fields:
                present = [f for f in unique_fields if f in data]
                if present:
                    where_clause = " AND ".join([f'"{f}" = :uq_{f}' for f in present])
                    uq_params = {f"uq_{f}": data[f] for f in present}
                    res = await data_session.execute(
                        text(f'SELECT id FROM {phys} WHERE {where_clause} LIMIT 1'), uq_params
                    )
                    row = res.fetchone()
                    if row:
                        existing_id = str(row[0])

            if existing_id:
                update_cols = [
                    k for k in data
                    if k not in _system_audit and k not in formula_names and k != "id"
                ]
                if update_cols:
                    set_parts = ", ".join([f'"{k}" = :upd_{k}' for k in update_cols])
                    set_parts += ", updated_on = :upd_updated_on"
                    set_parts += ", updated_at = CURRENT_TIMESTAMP"  # advance for incremental sync
                    if actor_id:
                        set_parts += ", updated_by = :upd_updated_by"
                    params: dict = {f"upd_{k}": data[k] for k in update_cols}
                    params["upd_updated_on"] = now
                    if actor_id:
                        params["upd_updated_by"] = actor_id
                    params["_rid"] = existing_id
                    await data_session.execute(
                        text(f'UPDATE {phys} SET {set_parts} WHERE id = :_rid'), params
                    )
                updated_count += 1
                linked_rows.append((data, existing_id))
            else:
                record_id = str(uuid.uuid4())
                extra: dict = {"created_on": now, "updated_on": now}
                if actor_id:
                    extra["created_by"] = actor_id
                    extra["updated_by"] = actor_id
                insert_cols = [k for k in data if k not in _system_audit and k not in formula_names]
                columns = ["id"] + insert_cols + list(extra.keys())
                values = [record_id] + [data[k] for k in insert_cols] + list(extra.values())
                placeholders = ", ".join([f":p{i}" for i in range(len(columns))])
                col_list = ", ".join([f'"{c}"' for c in columns])
                ins_params = {f"p{i}": v for i, v in enumerate(values)}
                await data_session.execute(
                    text(f"INSERT INTO {phys} ({col_list}) VALUES ({placeholders})"), ins_params
                )
                created_count += 1
                linked_rows.append((data, record_id))

        # Link attachments referenced across every imported row, stamping the
        # resolved record id for per-row enforcement.
        for data, rid in linked_rows:
            await self._link_attachments(table_id, data, record_id=rid)

        # Data plane first — see create_record for the ordering rationale.
        await commit_data_sessions(self.db)
        await self.db.commit()
        app_id, org_id = await self._get_app_and_org(table_id)
        await emit_event(
            db=self.db, org_id=org_id, event_category=EventCategory.DATA,
            event_type=EventType.RECORDS_IMPORTED, actor_id=actor_id, app_id=app_id,
            resource_type="table", resource_id=table_id,
            after={"table_id": table_id, "created": created_count, "updated": updated_count},
        )
        return {"created": created_count, "updated": updated_count}

    async def delete_record(self, table_id: str, record_id: str, actor_id: str | None = None) -> None:
        await self._assert_writable(table_id, "delete records from this table")
        phys = await self._get_physical_name(table_id)
        # The whole delete write set — row, tombstone, attachment rows, blob
        # outbox entry and the audit event — is data-plane, so it lands in one
        # transaction on one session and commits or rolls back as a unit.
        data_session = await self._data_db(table_id)

        # Fetch the record before deleting so workflows can use its data
        result = await data_session.execute(
            text(f"SELECT * FROM {phys} WHERE id = :id"), {"id": record_id}
        )
        row = result.fetchone()
        record = dict(row._mapping) if row else {"id": record_id}

        await ValidationService(self.db).validate(
            table_id=table_id, trigger="delete", data=record, record_id=record_id
        )

        # Rules engine — table-scoped bindings with fire_on='delete' (or
        # 'always') get one last chance to block the delete. The row passed
        # in is the existing-state snapshot; predicates can reference any
        # column to enforce "can't delete if X" rules.
        lc_record = {k.lower(): v for k, v in record.items() if not str(k).startswith("_")}
        await self._evaluate_table_rules(
            table_id, lc_record, record_id=record_id, actor_id=actor_id,
            operation="delete",
        )

        # Rows in other tables that point at this one through a real foreign
        # key block the delete. Say which, instead of failing on the FK.
        await self._refuse_delete_with_children(table_id, record_id)
        async with _as_referenced():
            await data_session.execute(
                text(f"DELETE FROM {phys} WHERE id = :id"), {"id": record_id}
            )
        # Record a tombstone so incremental/offline sync can drop this row from
        # cached corpora (a timestamp delta can't see a hard-deleted row).
        await data_session.execute(
            text(
                "INSERT INTO record_tombstones (id, table_id, record_id, deleted_at) "
                "VALUES (:id, :tid, :rid, CURRENT_TIMESTAMP)"
            ),
            {"id": str(uuid.uuid4()), "tid": table_id, "rid": record_id},
        )
        # Attachments stamped to this record die with it (rows now, blobs via
        # the deletion outbox) — committed atomically with the row delete below.
        await delete_record_attachments(
            data_session, table_id, record_id, control_db=self.db
        )

        app_id, org_id = await self._get_app_and_org(table_id)
        await emit_event(
            db=self.db, org_id=org_id, event_category=EventCategory.DATA,
            event_type=EventType.RECORD_DELETED, actor_id=actor_id, app_id=app_id,
            resource_type="record", resource_id=record_id,
            before={"table_id": table_id},
        )
        # Data plane first — see create_record for the ordering rationale.
        await commit_data_sessions(self.db)
        await self.db.commit()

        await _enqueue_workflow(self.db, table_id=table_id, trigger_type="record_deleted", record=record)
