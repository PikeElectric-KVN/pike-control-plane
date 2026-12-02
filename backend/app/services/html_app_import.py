"""Read a self-contained HTML app (the kind Claude generates) so the App Builder
can rebuild it as a Pike app.

Such a file carries its UI and its data together: markup, a `<style>` block, and
a `<script>` holding the data as a literal (`const RECORDS = [{...}, ...]`) next
to the code that renders it. The App Builder agent needs both, but not in the
same form:

  • The CODE it reads, and the page generator edits, so the rebuilt page keeps
    the original look. That is small — tens of KB.
  • The DATA it must never retype. 448 rows × 28 keys is ~300 KB, which is
    ~100K output tokens if the model wrote it into `insert_records`, with every
    value a chance for a typo. Rows are moved server-side instead
    (`ai_builder.load_html_dataset`).

So this module splits the file mechanically — no LLM involved — into
`{html, css, js}` with each dataset literal swapped for a placeholder
(`/*PIKE_DATASET:RECORDS*/[]`), plus the parsed rows and a per-column profile.
Everything else (table design, field types, wiring the page to live data) is
left to the agent.

The split is staged in `html_app_imports`, because a chat attachment lives for
one turn and rebuilding an app takes several.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import NotFoundError
from app.models.html_app_import import HtmlAppImport

PLACEHOLDER = "/*PIKE_DATASET:{name}*/[]"

# An embedded array is treated as a dataset only when it looks like table rows:
# a list of objects, more than one of them, more than one key. Config arrays
# such as `STATUS_ORDER = ['Production', ...]` stay in the code.
_MIN_ROWS = 2
_MIN_KEYS = 2

# Staged rows older than this are dropped the next time anything is staged.
_RETENTION = timedelta(days=7)

# Same cap the page schema enforces on html+css+js (`schemas/report.py`).
_PAGE_MAX_CHARS = 256 * 1024

# Columns every Pike table already has — a dataset key with one of these names
# would collide with it, so the suggested field name gets a prefix.
_RESERVED_FIELDS = {
    "id", "created_at", "updated_at", "created_by", "updated_by", "created_on", "updated_on",
}

# Key-candidate names, best first.
_KEY_HINTS = ("key", "id", "uuid", "guid", "serial", "code", "sku", "number", "no", "name")

_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_ISO_DATETIME_RE = re.compile(r"^\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}(:\d{2}(\.\d+)?)?(Z|[+-]\d{2}:?\d{2})?$")

_COMMENT_RE = re.compile(r"<!--.*?-->", re.S)
_SCRIPT_RE = re.compile(r"<script\b([^>]*)>(.*?)</script\s*>", re.I | re.S)
_STYLE_RE = re.compile(r"<style\b[^>]*>(.*?)</style\s*>", re.I | re.S)
_LINK_RE = re.compile(r"<link\b[^>]*>", re.I)
_TITLE_RE = re.compile(r"<title\b[^>]*>(.*?)</title\s*>", re.I | re.S)
_HEAD_RE = re.compile(r"<head\b[^>]*>.*?</head\s*>", re.I | re.S)
_BODY_RE = re.compile(r"<body\b([^>]*)>(.*?)(?:</body\s*>|$)", re.I | re.S)
_DOC_WRAPPER_RE = re.compile(r"<!doctype[^>]*>|</?html\b[^>]*>|</?body\b[^>]*>", re.I)
_ATTR_RE = re.compile(r"([a-zA-Z_:][\w:.-]*)\s*=\s*(\"[^\"]*\"|'[^']*'|[^\s>]+)")
# `const X =`, `let X =`, `var X =`, `window.X =` — the forms a generated app
# uses to declare its data.
_DECL_RE = re.compile(r"(?:\b(?:const|let|var)\s+|\bwindow\.)([A-Za-z_$][\w$]*)\s*=\s*")

# Libraries the page sandbox ships locally, so their CDN tags are dropped.
_VENDORED_LIBS = {
    "chartjs": re.compile(r"chart(?:\.umd)?(?:\.min)?\.js|/chart\.js[@/]", re.I),
    "leaflet": re.compile(r"leaflet", re.I),
}

_SANDBOX_WARNINGS = (
    (re.compile(r"\b(?:localStorage|sessionStorage|indexedDB)\b"),
     "uses browser storage (localStorage/sessionStorage) — not available in the page sandbox; keep that state in memory or in a Pike table"),
    (re.compile(r"\bfetch\s*\(|\bXMLHttpRequest\b"),
     "makes network requests (fetch/XHR) — blocked in the page sandbox; read data through Pike.query instead"),
    (re.compile(r"\b(?:alert|confirm|prompt)\s*\("),
     "uses alert/confirm/prompt — the sandbox silently ignores them; use in-page messages instead"),
    (re.compile(r"\.download\s*=|\bdownload\s*=\s*[\"']"),
     "triggers file downloads via <a download> — blocked in the sandbox; use Pike.downloadContent(content, filename, mimeType)"),
    (re.compile(r"\bwindow\.open\s*\("),
     "opens popup windows — blocked in the sandbox"),
)


@dataclass
class Dataset:
    var: str
    rows: list[dict[str, Any]]
    columns: list[dict[str, Any]]
    key_candidate: str | None
    origin: str  # "js" | "json-script"


@dataclass
class ParsedHtmlApp:
    title: str
    html: str
    css: str
    js: str
    libs: list[str] = field(default_factory=list)
    datasets: list[Dataset] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


# ── JS lexing ────────────────────────────────────────────────────────────────

def _skip_string(src: str, i: int) -> int:
    """`src[i]` is a quote; return the index just past the closing quote."""
    quote = src[i]
    i += 1
    n = len(src)
    while i < n:
        c = src[i]
        if c == "\\":
            i += 2
            continue
        if c == quote:
            return i + 1
        if c == "\n" and quote != "`":
            return i + 1  # unterminated line string — stop at the newline
        i += 1
    return n


def _skip_comment(src: str, i: int) -> int:
    """`src[i:i+2]` opens a comment; return the index just past it."""
    if src.startswith("//", i):
        end = src.find("\n", i)
        return len(src) if end == -1 else end
    end = src.find("*/", i + 2)
    return len(src) if end == -1 else end + 2


def _code_mask(src: str) -> bytearray:
    """1 at every index inside a string or comment, 0 at real code — so a
    declaration-looking match inside a string literal is not taken for one."""
    mask = bytearray(len(src))
    i, n = 0, len(src)
    while i < n:
        c = src[i]
        if c in "'\"`":
            end = _skip_string(src, i)
        elif c == "/" and i + 1 < n and src[i + 1] in "/*":
            end = _skip_comment(src, i)
        else:
            i += 1
            continue
        mask[i:end] = b"\x01" * (end - i)
        i = end
    return mask


def _literal_end(src: str, start: int) -> int:
    """`src[start]` opens a `[`/`{` literal; return the index just past its
    matching close, or -1 if it never closes. Brackets inside strings and
    comments don't count."""
    depth = 0
    i, n = start, len(src)
    while i < n:
        c = src[i]
        if c in "'\"`":
            i = _skip_string(src, i)
            continue
        if c == "/" and i + 1 < n and src[i + 1] in "/*":
            i = _skip_comment(src, i)
            continue
        if c in "[{(":
            depth += 1
        elif c in "]})":
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    return -1


_JS_ESCAPES = {"n": "\n", "t": "\t", "r": "\r", "b": "\b", "f": "\f", "v": "\v", "0": "\0"}


def _decode_js_string(body: str) -> str:
    out: list[str] = []
    i, n = 0, len(body)
    while i < n:
        c = body[i]
        if c != "\\" or i + 1 >= n:
            out.append(c)
            i += 1
            continue
        nxt = body[i + 1]
        if nxt == "u" and re.fullmatch(r"[0-9a-fA-F]{4}", body[i + 2:i + 6]):
            out.append(chr(int(body[i + 2:i + 6], 16)))
            i += 6
        elif nxt == "x" and re.fullmatch(r"[0-9a-fA-F]{2}", body[i + 2:i + 4]):
            out.append(chr(int(body[i + 2:i + 4], 16)))
            i += 4
        elif nxt == "\n":
            i += 2  # line continuation
        else:
            out.append(_JS_ESCAPES.get(nxt, nxt))
            i += 2
    return "".join(out)


def _js_literal_to_json(src: str) -> str:
    """Rewrite a JS array/object literal as JSON: quote bare keys, turn single-
    quoted and backtick strings into JSON strings, drop comments and trailing
    commas, map `undefined`/`NaN`/`Infinity` to null. Data-only — a literal with
    expressions in it fails `json.loads` afterwards and is left alone."""
    out: list[str] = []
    i, n = 0, len(src)
    while i < n:
        c = src[i]
        if c in "'\"`":
            end = _skip_string(src, i)
            out.append(json.dumps(_decode_js_string(src[i + 1:end - 1])))
            i = end
        elif c == "/" and i + 1 < n and src[i + 1] in "/*":
            i = _skip_comment(src, i)
        elif c == ",":
            j = i + 1
            while j < n and (src[j].isspace() or (src[j] == "/" and j + 1 < n and src[j + 1] in "/*")):
                j = _skip_comment(src, j) if src[j] == "/" else j + 1
            if j < n and src[j] in "]}":
                i += 1  # trailing comma
                continue
            out.append(c)
            i += 1
        elif c.isalpha() or c in "_$" or c.isdigit() or c in ".+-":
            m = re.match(r"[\w$.+-]+", src[i:])
            tok = m.group(0)
            j = i + len(tok)
            while j < n and src[j].isspace():
                j += 1
            if j < n and src[j] == ":" and not tok[0].isdigit() and tok[0] not in ".+-":
                out.append(json.dumps(tok))  # bare object key
            elif tok in ("true", "false", "null"):
                out.append(tok)
            elif tok in ("undefined", "NaN", "Infinity", "-Infinity"):
                out.append("null")
            else:
                try:
                    num = float(tok)
                    out.append(str(int(num)) if num.is_integer() and "." not in tok and "e" not in tok.lower() else repr(num))
                except ValueError:
                    out.append(tok)  # an expression — json.loads will reject it
            i += len(tok)
        else:
            out.append(c)
            i += 1
    return "".join(out)


def _parse_literal(text: str) -> Any:
    try:
        return json.loads(text)
    except ValueError:
        pass
    try:
        return json.loads(_js_literal_to_json(text))
    except ValueError:
        return None


def _is_table(value: Any) -> bool:
    if not isinstance(value, list) or len(value) < _MIN_ROWS:
        return False
    if not all(isinstance(r, dict) for r in value):
        return False
    keys: set[str] = set()
    for r in value:
        keys.update(r.keys())
    return len(keys) >= _MIN_KEYS


def _extract_js_datasets(js: str) -> tuple[str, list[tuple[str, list[dict]]]]:
    """Find `const X = [ {...}, ... ]` style literals that hold table rows.
    Returns the code with each one replaced by a placeholder, and the rows."""
    mask = _code_mask(js)
    found: list[tuple[int, int, str, list[dict]]] = []
    for m in _DECL_RE.finditer(js):
        if mask[m.start()]:
            continue
        i = m.end()
        while i < len(js) and (js[i].isspace() or (js[i] == "/" and js[i + 1:i + 2] in ("/", "*"))):
            i = _skip_comment(js, i) if js[i] == "/" else i + 1
        if i >= len(js) or js[i] != "[":
            continue
        end = _literal_end(js, i)
        if end == -1:
            continue
        value = _parse_literal(js[i:end])
        if _is_table(value):
            found.append((i, end, m.group(1), value))

    out: list[str] = []
    datasets: list[tuple[str, list[dict]]] = []
    pos = 0
    seen: set[str] = set()
    for start, end, name, rows in found:
        if start < pos:
            continue  # nested inside a dataset already taken
        var = name
        n = 2
        while var in seen:
            var, n = f"{name}_{n}", n + 1
        seen.add(var)
        out.append(js[pos:start])
        out.append(PLACEHOLDER.format(name=var))
        pos = end
        datasets.append((var, rows))
    out.append(js[pos:])
    return "".join(out), datasets


# ── Column profiling ─────────────────────────────────────────────────────────

def _field_name(key: str) -> str:
    """`leaseStart` → `lease_start`; safe as a Pike column name."""
    s = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", str(key))
    s = re.sub(r"[^0-9a-zA-Z]+", "_", s.strip().lower()).strip("_") or "column"
    if s[0].isdigit():
        s = f"col_{s}"
    if s in _RESERVED_FIELDS:
        s = f"src_{s}"
    return s[:60]


def _label(key: str) -> str:
    s = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", str(key))
    s = re.sub(r"[_\-]+", " ", s).strip()
    return " ".join(w if w.isupper() and len(w) > 1 else w.capitalize() for w in s.split()) or str(key)


def _suggest_type(values: list[Any]) -> tuple[str, str | None]:
    """(suggested Pike field_type, note) from a column's non-empty values.

    Uses the column types the App Builder's create_table_with_fields actually
    creates (`_STANDARD_COLUMN_TYPES` in builder_handlers) — it quietly turns
    anything else, `integer` and `textarea` included, into text."""
    if not values:
        return "text", "always empty"
    if all(isinstance(v, bool) for v in values):
        return "boolean", None
    if all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in values):
        if all(float(v).is_integer() for v in values):
            if set(values) <= {0, 1}:
                return "bigint", "0/1 flag — boolean also fits; the page must map it back"
            if any(isinstance(v, float) for v in values):
                return "number", "whole numbers written as floats (e.g. 9.0)"
            return "bigint", None
        return "number", None
    if all(isinstance(v, (dict, list)) for v in values):
        return "json", None
    if all(isinstance(v, str) for v in values):
        if all(_ISO_DATE_RE.match(v) for v in values):
            return "date", "YYYY-MM-DD"
        if all(_ISO_DATETIME_RE.match(v) for v in values):
            return "datetime", f"format like '{values[0]}' — the page must format it back"
        longest = max(len(v) for v in values)
        if longest > 4096:
            return "text", f"values up to {longest} chars — over the 4096-char text column"
        if any("\n" in v for v in values):
            return "text", "multi-line"
        return "text", None
    return "text", "mixed value types"


def _profile(rows: list[dict]) -> tuple[list[dict], str | None]:
    keys: list[str] = []
    for r in rows:
        for k in r:
            if k not in keys:
                keys.append(k)
    used: set[str] = set()
    columns: list[dict] = []
    for key in keys:
        raw = [r.get(key) for r in rows]
        values = [v for v in raw if v is not None and v != ""]
        ftype, note = _suggest_type(values)
        name = _field_name(key)
        base, n = name, 2
        while name in used:
            name, n = f"{base}_{n}", n + 1
        used.add(name)
        scalars = [json.dumps(v, sort_keys=True) for v in values if not isinstance(v, (dict, list))]
        distinct = sorted(set(scalars))
        col: dict[str, Any] = {
            "key": key,
            "field": name,
            "label": _label(key),
            "type": ftype,
            "non_null": len(values),
            "unique": len(values) == len(rows) and len(distinct) == len(rows),
            "examples": [json.loads(s) for s in distinct[:3]],
        }
        if note:
            col["note"] = note
        if ftype == "text" and len(rows) >= 20 and 0 < len(distinct) <= 12:
            col["choices"] = [json.loads(s) for s in distinct]
        columns.append(col)

    key_candidate = None
    unique_cols = [c for c in columns if c["unique"] and c["type"] in ("text", "bigint")]
    for hint in _KEY_HINTS:
        hit = next((c for c in unique_cols if c["key"].lower() == hint), None) \
            or next((c for c in unique_cols if hint in c["key"].lower()), None)
        if hit:
            key_candidate = hit["key"]
            break
    if key_candidate is None and unique_cols:
        key_candidate = unique_cols[0]["key"]
    return columns, key_candidate


# ── Document split ───────────────────────────────────────────────────────────

def _attrs(tag_attrs: str) -> dict[str, str]:
    return {k.lower(): v.strip("\"'") for k, v in _ATTR_RE.findall(tag_attrs or "")}


def parse_html_app(source: str) -> ParsedHtmlApp:
    """Split an HTML document into page parts and embedded datasets."""
    doc = _COMMENT_RE.sub("", source)
    title_m = _TITLE_RE.search(doc)
    title = re.sub(r"\s+", " ", title_m.group(1)).strip() if title_m else ""

    libs: list[str] = []
    warnings: list[str] = []
    kept_tags: list[str] = []
    js_parts: list[str] = []
    datasets: list[Dataset] = []
    json_n = 0

    def _script(m: re.Match) -> str:
        """Route one <script>: CDN library, JSON data island, or inline code.
        Returns what stays in the markup in its place."""
        nonlocal json_n
        attrs = _attrs(m.group(1))
        body = m.group(2)
        src = attrs.get("src")
        stype = (attrs.get("type") or "").lower()
        if src:
            for lib, pattern in _VENDORED_LIBS.items():
                if pattern.search(src):
                    if lib not in libs:
                        libs.append(lib)
                    return ""
            kept_tags.append(m.group(0))
            warnings.append(f"loads an external script from {src} — it only works while that URL is reachable")
            return ""
        if "json" in stype:
            value = _parse_literal(body.strip())
            if _is_table(value):
                json_n += 1
                var = attrs.get("id") or f"DATA_{json_n}"
                datasets.append(Dataset(var=var, rows=value, columns=[], key_candidate=None, origin="json-script"))
                return f'<script type="application/json" id="{attrs.get("id", var)}" data-pike-dataset="{var}">[]</script>'
            return m.group(0)
        if stype and stype not in ("text/javascript", "application/javascript", "module"):
            return m.group(0)  # a template or other non-JS block — leave it in the markup
        if stype == "module":
            warnings.append("contains an ES module script — `import` statements will not resolve in the page sandbox")
        js_parts.append(body.strip("\n"))
        return ""

    # Head: keep stylesheet/font links (they load fine from the sandbox), drop
    # the rest (meta, title, icons).
    head_m = _HEAD_RE.search(doc)
    head = head_m.group(0) if head_m else ""
    for link in _LINK_RE.findall(head):
        rel = _attrs(link[5:-1]).get("rel", "").lower()
        if "stylesheet" in rel or "preconnect" in rel:
            kept_tags.append(link)
    css_parts = [s.strip("\n") for s in _STYLE_RE.findall(head)]
    _SCRIPT_RE.sub(_script, head)

    body_m = _BODY_RE.search(doc)
    if body_m:
        body_attrs = _attrs(body_m.group(1))
        if body_attrs.get("style") or body_attrs.get("class"):
            warnings.append("sets class/style on <body> — move those onto a wrapper element")
        body = body_m.group(2)
        # Scripts parked after </body> still run in a browser.
        body += "\n" + "".join(m.group(0) for m in _SCRIPT_RE.finditer(doc[body_m.end():]))
    else:
        body = _HEAD_RE.sub("", doc)
        body = _DOC_WRAPPER_RE.sub("", body)
    css_parts += [s.strip("\n") for s in _STYLE_RE.findall(body)]
    body = _STYLE_RE.sub("", body)
    body = _SCRIPT_RE.sub(_script, body)

    js, js_datasets = _extract_js_datasets("\n\n".join(p for p in js_parts if p.strip()))
    for var, rows in js_datasets:
        datasets.append(Dataset(var=var, rows=rows, columns=[], key_candidate=None, origin="js"))
    for ds in datasets:
        ds.columns, ds.key_candidate = _profile(ds.rows)

    html = body.strip()
    if kept_tags:
        html = "\n".join(kept_tags) + "\n" + html
    css = "\n\n".join(p for p in css_parts if p.strip())

    for pattern, message in _SANDBOX_WARNINGS:
        if pattern.search(js) or pattern.search(html):
            warnings.append(message)
    size = len(html) + len(css) + len(js)
    if size > _PAGE_MAX_CHARS:
        warnings.append(
            f"the code is {size // 1024} KB without its data — over the {_PAGE_MAX_CHARS // 1024} KB "
            "page limit; split it into several pages"
        )
    return ParsedHtmlApp(title=title, html=html, css=css, js=js, libs=libs,
                         datasets=datasets, warnings=warnings)


# ── Staging ──────────────────────────────────────────────────────────────────

async def stage(db: AsyncSession, *, app_id: str, name: str, raw: bytes) -> tuple[HtmlAppImport, ParsedHtmlApp]:
    """Parse an attached HTML file and persist the result for later turns.
    Re-attaching identical bytes to the same app reuses the existing row."""
    parsed = parse_html_app(raw.decode("utf-8", errors="replace"))
    digest = hashlib.sha256(raw).hexdigest()
    existing = (await db.execute(
        select(HtmlAppImport).where(
            HtmlAppImport.app_id == app_id, HtmlAppImport.content_hash == digest,
        ).order_by(HtmlAppImport.created_at.desc())
    )).scalars().first()
    if existing:
        return existing, parsed

    await db.execute(delete(HtmlAppImport).where(HtmlAppImport.created_at < datetime.utcnow() - _RETENTION))
    row = HtmlAppImport(
        app_id=app_id,
        source_name=(name or "app.html")[:255],
        content_hash=digest,
        code={"html": parsed.html, "css": parsed.css, "js": parsed.js},
        datasets=[
            {"var": d.var, "origin": d.origin, "key_candidate": d.key_candidate,
             "columns": d.columns, "rows": d.rows}
            for d in parsed.datasets
        ],
        meta={"title": parsed.title, "libs": parsed.libs, "warnings": parsed.warnings,
              "datasets_summary": [_dataset_summary(d.var, d.rows, d.key_candidate, d.columns)
                                   for d in parsed.datasets]},
    )
    db.add(row)
    await db.commit()
    return row, parsed


async def get_import(db: AsyncSession, *, app_id: str, import_id: str) -> HtmlAppImport:
    row = (await db.execute(
        select(HtmlAppImport).where(HtmlAppImport.id == import_id, HtmlAppImport.app_id == app_id)
    )).scalar_one_or_none()
    if not row:
        raise NotFoundError(
            f"HTML import '{import_id}' not found in this app — it may have expired "
            "(imports are kept for 7 days). Ask the user to attach the file again."
        )
    return row


def _dataset_summary(var: str, rows: list, key_candidate: str | None, columns: list[dict]) -> dict:
    return {
        "name": var,
        "rows": len(rows),
        "key_candidate": key_candidate,
        "columns": [{"key": c["key"], "field": c["field"], "type": c["type"]} for c in columns],
    }


async def recent_imports(db: AsyncSession, *, app_id: str) -> list[dict[str, Any]]:
    """Staged HTML apps for this app, newest first — what `inspect_schema`
    lists so a turn without the attachment can still load and build from it.
    Reads the summary kept in `meta`, not the rows, since inspect_schema runs
    on nearly every turn."""
    rows = (await db.execute(
        select(HtmlAppImport.id, HtmlAppImport.source_name, HtmlAppImport.created_at, HtmlAppImport.meta)
        .where(HtmlAppImport.app_id == app_id,
               HtmlAppImport.created_at >= datetime.utcnow() - _RETENTION)
        .order_by(HtmlAppImport.created_at.desc())
        .limit(5)
    )).all()
    out: list[dict[str, Any]] = []
    for import_id, source_name, created_at, meta in rows:
        summary = (meta or {}).get("datasets_summary")
        if summary is None:  # staged before the summary was kept
            imp = await db.get(HtmlAppImport, import_id)
            summary = [_dataset_summary(d["var"], d["rows"], d.get("key_candidate"), d["columns"])
                       for d in imp.datasets or []]
        out.append({
            "import_id": import_id,
            "file": source_name,
            "staged_at": created_at.isoformat(timespec="seconds"),
            "datasets": summary,
        })
    return out


def find_dataset(imp: HtmlAppImport, var: str) -> dict:
    for ds in imp.datasets or []:
        if ds["var"] == var:
            return ds
    names = ", ".join(d["var"] for d in imp.datasets or []) or "none"
    raise NotFoundError(f"Dataset '{var}' not found in import {imp.id}. Datasets: {names}.")


# ── What the model sees ──────────────────────────────────────────────────────

# The App Builder reads the code in its chat context; past this it gets the
# head of it (the page generator always receives the full code from staging).
_SUMMARY_CODE_CHARS = 60_000

# First line of the summary. `attachment_history_note` reads it back out of a
# turn's content, so the two must stay in step.
_SUMMARY_HEADER = "[HTML app attachment: {name} — import_id: {id}]"
_SUMMARY_HEADER_RE = re.compile(
    r"^\[HTML app attachment: (.+?) — import_id: ([0-9a-f-]{36})\]", re.M,
)


def summarize_for_model(imp: HtmlAppImport) -> str:
    """The text block that stands in for the raw file in the agent's context."""
    meta = imp.meta or {}
    lines = [
        _SUMMARY_HEADER.format(name=imp.source_name, id=imp.id),
        f"Title: {meta.get('title') or '(none)'}",
    ]
    if meta.get("libs"):
        names = {"chartjs": "Chart.js", "leaflet": "Leaflet"}
        lines.append("Libraries (provided locally by Pike pages): "
                     + ", ".join(names.get(lib, lib) for lib in meta["libs"]))
    for w in meta.get("warnings") or []:
        lines.append(f"Warning: the app {w}.")

    datasets = imp.datasets or []
    if datasets:
        lines.append("")
        lines.append(
            "EMBEDDED DATASETS — removed from the code below and staged server-side. "
            "Load them with ai_builder.load_html_dataset; NEVER retype rows into insert_records."
        )
        for ds in datasets:
            rows = ds["rows"]
            lines.append("")
            lines.append(
                f"Dataset `{ds['var']}`: {len(rows)} rows, {len(ds['columns'])} columns. "
                f"Key candidate: {ds.get('key_candidate') or 'none (no unique column)'}."
            )
            lines.append("  js key → suggested field (type) · non-empty · notes")
            for c in ds["columns"]:
                extras = []
                if c.get("unique"):
                    extras.append("unique")
                if c.get("note"):
                    extras.append(c["note"])
                if c.get("choices"):
                    extras.append("values: " + ", ".join(json.dumps(v) for v in c["choices"]))
                elif c.get("examples"):
                    extras.append("e.g. " + ", ".join(json.dumps(v)[:60] for v in c["examples"]))
                lines.append(
                    f"  {c['key']} → {c['field']} ({c['type']}) · {c['non_null']}/{len(rows)}"
                    + (f" · {'; '.join(extras)}" if extras else "")
                )
            lines.append("  First rows: " + json.dumps(rows[:2], default=str)[:2000])
    else:
        lines.append("")
        lines.append("No embedded datasets found — the app is static markup/code only.")

    code = imp.code or {}
    body = (
        f"<<<HTML>>>\n{code.get('html', '')}\n<<<CSS>>>\n{code.get('css', '')}\n"
        f"<<<JS>>>\n{code.get('js', '')}"
    )
    lines.append("")
    if len(body) > _SUMMARY_CODE_CHARS:
        lines.append(
            f"SOURCE CODE (first {_SUMMARY_CODE_CHARS // 1000} KB of {len(body) // 1000} KB; "
            "datasets appear as /*PIKE_DATASET:NAME*/[] placeholders):"
        )
        lines.append(body[:_SUMMARY_CODE_CHARS])
    else:
        lines.append("SOURCE CODE (datasets appear as /*PIKE_DATASET:NAME*/[] placeholders):")
        lines.append(body)
    return "\n".join(lines)


def attachment_history_note(content: Any) -> str:
    """A line per HTML app staged in this turn's content, for the copy of the
    user's message that is saved to chat history.

    History replays only the message text — the attachment summary is gone the
    next turn. Without this, "Build exactly this plan" after a planning turn
    reaches an agent that no longer knows the import exists.
    """
    if not isinstance(content, list):
        return ""
    notes: list[str] = []
    for block in content:
        if isinstance(block, dict) and block.get("type") == "text":
            for m in _SUMMARY_HEADER_RE.finditer(block.get("text") or ""):
                notes.append(f"[Attached HTML app: {m.group(1)} — import_id: {m.group(2)}]")
    return ("\n\n" + "\n".join(dict.fromkeys(notes))) if notes else ""
