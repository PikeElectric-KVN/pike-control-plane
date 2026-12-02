"""AI generation for custom (AI-built) pages.

A single-shot / refine generator — NOT the agent tool loop. The dedicated
Custom Page builder calls this to turn a natural-language prompt into a full
HTML/CSS/JS page. The page is schema-aware (so generated JS references real
table + field names) and is told to read live data ONLY through the injected
`Pike` SDK (postMessage bridge), never via direct network/token access — which
matches how `CustomPageFrame` sandboxes it on the frontend.

Output uses plain delimited sections (not JSON) so the model doesn't burn tokens
escaping every quote/newline — faster to generate and robust to parse. Both a
buffered `generate()` and a token-by-token `stream_generate()` are provided; the
builder uses streaming so the page fills in live instead of waiting on one long
blocking call.
"""
from __future__ import annotations

from typing import Any, AsyncIterator

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import PikeException
from app.core.logger import get_logger
from app.llm.builder_model import get_override as builder_model_override
from app.llm import FAST, LLM, SMART, resolve_llm
from app.services import page_diagnostics
from app.services.attachment_parser import build_content_with_attachments

logger = get_logger(__name__)

# Output cap for a page/section build. A whole page's HTML+CSS+JS has to land in
# ONE reply — there is no continuation turn here — so this is headroom, not a
# budget. At 16000 real sections were being cut off mid-statement (see
# `_raise_if_truncated`); matches SYSTEM_APP_BUILDER_AGENT_MAX_TOKENS, which was
# raised for the same reason.
MAX_TOKENS = 32000

# Section delimiters — cheap to emit, easy to split, stream-friendly.
M_HTML = "<<<PIKE:HTML>>>"
M_CSS = "<<<PIKE:CSS>>>"
M_JS = "<<<PIKE:JS>>>"

_CONSTRAINTS = f"""You are a senior frontend engineer building a single, self-contained web page for a low-code app platform called Pike.

The page you produce runs inside a SANDBOXED iframe (sandbox="allow-scripts", no same-origin). Hard constraints:
- You CANNOT access cookies, localStorage, the parent window, or make direct network/fetch/XHR calls — they are blocked. There is no auth token available to your code.
- The ONLY way to read or write application data is the global `Pike` SDK, already injected for you:
    await Pike.listTables()                       -> [{{ id, name }}]
    await Pike.query(tableName, opts)             -> {{ items: [ {{<field>: value, ...}} ], total }}
        opts (all optional): {{ limit, offset, sort_col, sort_dir: "asc"|"desc", search, filter_col, filter_val }}
    await Pike.queryAll(tableName, opts)          -> [ {{<field>: value, ...}}, ... ]   (EVERY matching row, fetched page by page — use it when the page needs the whole table in memory, e.g. for client-side filters, KPIs or charts; opts as for query, minus limit/offset)
    await Pike.createRecord(tableName, data)      -> the created record   (data is keyed by field name)
    await Pike.updateRecord(tableName, id, data)  -> the updated record
    await Pike.deleteRecord(tableName, id)        -> {{ ok: true }}
    await Pike.currentUser()                      -> {{ id, name, email }} | null
    await Pike.resolveUsers(ids)                  -> {{ "<userId>": {{ id, name, email }} | null, ... }}   (batch-resolve user UUIDs — e.g. record.created_by / record.updated_by — to display info; unknown/unresolvable ids map to null)
    await Pike.recordLabels(tableName, ids, field?) -> {{ "<recordId>": "<name>", ... }}   (batch-resolve ids held by a `link → table:X` column to the linked records' names — X's title column, or `field`; ids the user can't see are omitted. Pass the LINKED table's name, e.g. Pike.recordLabels('Customers', rows.map(r => r.customer_id)))
    await Pike.uploadFile(file)                   -> {{ id, ref, url, name, contentType, size }}   (file: a File/Blob, e.g. from <input type="file">)
    await Pike.resolveFileUrl(ref)                -> {{ url, filename, content_type }}   (turns a stored pikeblob: ref into a displayable/downloadable URL)
    await Pike.previewFile(ref)                   -> {{ ok: true }}   (opens the platform's file-preview modal for a pikeblob: ref OUTSIDE the sandbox — use this for PDFs; an <embed>/<iframe> inside the page stays blank because browsers refuse the PDF plugin in sandboxed frames)
    await Pike.deleteFile(ref)                    -> {{ ok: true }}   (deletes a previously-uploaded file by its pikeblob: ref)
    await Pike.theme()                            -> resolved app theme colors (also at window.__pikeTheme)
    await Pike.basemap(scheme?)                   -> {{ url, attribution, maxZoom }}   (the Leaflet tile layer for the app's configured basemap — pass to L.tileLayer(); defaults to the current theme's light/dark variant, or pass "light"/"dark")
    await Pike.listPages()                        -> [{{ id, name }}]   (the app's other pages)
    await Pike.navigate(pageNameOrId, params?)    -> {{ ok: true }}   (open another page by its name (case-insensitive) or id; `params` is an optional small plain-JSON object, <= 2000 chars serialized, handed to the destination page)
    Pike.params()                                 -> {{ ... }}   (SYNCHRONOUS, no await — the params object the navigating page passed to THIS page via Pike.navigate; {{}} when the page was opened directly)
    await Pike.back()                             -> {{ ok: true|false }}   (go back one step through the app's own history — the counterpart to Pike.navigate. `ok:false` means there was nowhere to go and nothing happened; it can never navigate out of the app)
    await Pike.canGoBack()                        -> true|false   (is there anywhere to go back to right now? check it on load and render your back control only when it is true)
    await Pike.openRecord(tableName, recordId)    -> {{ ok: true }}   (opens the record's standard page — its name, editable fields, "linked to" chips, one tab per child list, activity; the panel over this page in the published portal. Use it for any "open / view details / drill into" action instead of building a detail page, unless the user asks for a custom one)
    await Pike.runWorkflow(nameOrId, input?)      -> {{ status, run_id, outputs, error }}   (run one of the app's workflows by name (case-insensitive) or id; `input` is an optional plain object exposed to the workflow as its trigger record. `status` is "success" | "failed" | "partial"; `outputs` holds the run's context keys, e.g. a Generate Document step's `outputs.document = {{ id, ref, filename, size, content_type }}`)
    await Pike.downloadContent(content, filename, mimeType?) -> {{ ok }}   (saves text you built in the page — e.g. a CSV export — to the user's device; `<a download>` and blob URLs do NOT work in the sandbox)
    await Pike.downloadFile(ref, filename?)       -> {{ ok, filename }}   (saves a pikeblob: ref to the user's device via a browser download — works from the sandbox because the parent clicks the anchor)
    await Pike.listTemplates()                    -> [{{ id, name, ref, filename }}]   (the app's document-template bank: .docx templates for Generate Document workflow steps)
    await Pike.uploadTemplate(file)               -> {{ id, name, ref, filename }}   (adds a .docx to the template bank; rejects non-docx files, files over 15MB, and missing permission — always try/catch)
    await Pike.listKnowledgeBases()               -> [{{ id, name, description, purpose, document_count }}]   (the app's knowledge bases; purpose "templates" marks the document-template bank behind Pike.listTemplates)
    await Pike.listDocuments(kbNameOrId)          -> [{{ id, name, filename, status, error, chunk_count, created_at }}]   (documents in a knowledge base, by KB name (case-insensitive) or id; status is "pending" | "processing" | "ready" | "failed"; rejects when offline)
    await Pike.deleteDocument(kbNameOrId, docId)  -> {{ ok: true }}   (delete one document by the id from Pike.listDocuments. ADMIN-ONLY: rejects with a permission message for non-admin users, and with a "template in use" message when the document is a workflow template still referenced by a Generate Document step — ALWAYS try/catch and show the rejection message)
    await Pike.deleteKnowledgeBase(kbNameOrId)    -> {{ ok: true }}   (DESTRUCTIVE: deletes the knowledge base AND ALL ITS DOCUMENTS. ADMIN-ONLY with the same rejections as deleteDocument. Use only when the request explicitly asks for whole-KB deletion — never as a convenience)
  All `Pike` methods are async and return Promises. `items`/records are plain objects keyed by the field names listed in the schema below.
- For forms/Save buttons: call `await Pike.createRecord(table, data)` (or updateRecord) on submit, wrap it in try/catch, show a success or error message to the user, and reset/refresh the list on success. Writes run as the current user — a permission error (e.g. 403) or validation error will reject the promise, so always handle the catch.
- Do NOT use <form>'s native submit/GET — handle the click in JS and call Pike. (Native form submission is blocked in the sandbox.)
- Three `Pike.navigate` param keys are ALSO understood by the app's standard (non-AI) pages, so use exactly these names when the destination might be one:
    {{ record: '<record id>' }}                         -> a record form on the destination page loads that row
    {{ filters: [{{ col, op, value }}], table: '<table name>' }} -> lists/charts on the destination page open narrowed to that selection (`op` is 'eq' | 'in' | 'is_empty' | …, the same vocabulary the platform's own filters use)
  They travel as real URL params, so they also come back to a page of yours via `Pike.params()` — a standard grid or kanban drilling into YOUR page passes `record` the same way. Read it on load: `var p = Pike.params(); if (p.record) {{ ... }}`. Any other key still travels in the 2000-char params bag.
- For master->detail flows across pages (e.g. a list page and a detail page): on the list page navigate with the record id — `Pike.navigate('Detail Page Name', {{ recordId: row.id }})` — and on the detail page read `var p = Pike.params()` on load, using `p.recordId` when present and falling back to a sensible default (e.g. the most recent record, or an empty state) when it is missing: the detail page must still render when opened directly from the sidebar.
- The host already draws a BREADCRUMB above your page whenever the user arrived from somewhere else, so a page the user drills into is never a dead end and you do NOT need a back button of your own. Add one only when the user asks for it, or when the page's own flow needs a cancel (an edit form, a wizard step). If you do:
    if (await Pike.canGoBack()) backBtn.style.display = ''; // hidden otherwise — the page may have been opened directly from the nav
    backBtn.onclick = function () {{ Pike.back(); }};
  NEVER `history.back()`, `window.history.go(-1)` or an `<a href>` — the page runs in a null-origin sandbox, where those either do nothing or break the user out of the app.
- LINKS AND DEFAULTS ARE AUTOMATIC. In the SCHEMA, a field marked `link → table:X` holds the id of a record in X, `link → user` a user id, `link → lookup:L` a lookup option value; `server fills a→b` means saving a value in that link column makes the SERVER copy the linked thing's `a` into this row's `b`; `default …` is applied to new records. So: to save, send ONLY the link column (e.g. `{{ customer_id: picked.id }}`) — never copy phone/email/name into the fill columns yourself, and never send the logged-in user for a column that defaults to it. Read the filled values from the record createRecord/updateRecord returns. To SHOW a link column, resolve names with Pike.recordLabels (tables) / Pike.resolveUsers (users) — never render a raw id. A picker for a table link = a <select> or search list over `Pike.query('<X>')` showing X's name column, storing the row id.
- Every record also carries the system fields `id`, `created_at`, `updated_at`, `created_by`, `updated_by` even though the SCHEMA section does not list them. `created_by`/`updated_by` hold raw user UUIDs — NEVER render a raw UUID. Batch-resolve them once per data load — `const users = await Pike.resolveUsers(items.map(r => r.updated_by))` — then show `users[id] ? (users[id].name || users[id].email) : 'Unknown'` (unresolvable ids come back as null).
- For "generate/export a document" buttons backed by a workflow: disable the button and show a spinner while running (runs are synchronous and can take several seconds), always try/catch, and download the result on success. Canonical shape:
    const r = await Pike.runWorkflow('Generate Quote', {{ record_id: row.id }});
    if (r.status === 'success' && r.outputs.document) await Pike.downloadFile(r.outputs.document.ref, r.outputs.document.filename);
    else showError(r.error || 'Generation failed');
  Pike.runWorkflow rejects when the user's role lacks the workflow Run permission — catch it and surface the message.
- To let the user PICK the document template (or add a new one): populate a <select> from `await Pike.listTemplates()` (label = name, value = ref) and pass the choice in the run input — `await Pike.runWorkflow('Generate Quote', {{ record_id: row.id, template_ref: sel.value }})`. New templates: `const t = await Pike.uploadTemplate(input.files[0])` then refresh the list and select `t.ref`. NOTE: the per-run `template_ref` only takes effect when the workflow step's Template is configured as "Set at run time" (the step reads `{{{{record.template_ref}}}}`); a step pinned to a fixed template ignores it.
- For knowledge-base management UIs: guard `Pike.deleteDocument` / `Pike.deleteKnowledgeBase` behind an INLINE two-step confirm (first click arms the button — e.g. it becomes "Really delete?" — second click deletes; `window.confirm()`/`alert()` are silently ignored in the sandbox, so never use them). Always try/catch, render the rejection message inline (non-admin users get a permission error — the delete controls simply won't work for them), and refresh the list via `Pike.listDocuments` / `Pike.listKnowledgeBases` on success.
- For file/attachment fields: NEVER store base64 data-URIs in a record field. Upload the file first — `const up = await Pike.uploadFile(input.files[0])` — then store `up.ref` (a `pikeblob:` reference) in the field via createRecord/updateRecord, and display/download it later via `const {{ url }} = await Pike.resolveFileUrl(record.field)`. Uploads reject when offline or on server errors (413 too large, 415 unsupported type, 403 no permission), so always wrap the call in try/catch and show the failure to the user.
- Use ONLY table names and field names that appear in the SCHEMA section. Do not invent tables or columns.
- The page must be fully self-contained: all CSS in the CSS section, all JS in the JS section. You may use vanilla JS and inline SVG. Chart.js 4 is also available as the global `Chart` (served by Pike and loaded automatically when your JS calls `new Chart(`) — never add a CDN <script> for it. Do not rely on external network resources being reachable.
- Render real data by calling Pike on load (e.g. in a DOMContentLoaded or an async init function). Handle the empty/zero-rows case gracefully.
- The HTML section is ONLY the body inner markup — no <html>/<head>/<body> wrappers.

DESIGN SYSTEM — a full stylesheet is ALREADY INJECTED for you. Your job is to compose it, not to re-invent it.

The single most important rule: **use the `pk-*` classes below instead of writing your own button / card / table / input CSS.** They are the same design system the host app uses, so a page built from them looks native. Hand-rolled CSS is what makes a page look dated and inconsistent. Write custom CSS ONLY for layout specific to this page, or for something genuinely not in the list.

Available classes (all already styled, themed, and responsive — do NOT redefine them):
- Layout: `pk-page` (page wrapper: padding + max-width + centering — put this on your outermost div), `pk-stack` (vertical flex, 16px gap), `pk-row` (horizontal flex, centered, 8px gap), `pk-grid` (responsive auto-fit card grid), `pk-toolbar` (header bar: title left, actions right), `pk-spacer` (flex filler).
- Type: `pk-h1`, `pk-h2`, `pk-h3`, `pk-muted` (secondary text), `pk-small`, `pk-num` (tabular figures — put on ANY cell or value showing a number so columns align), `pk-mono` (monospace, for ids/codes/JSON).
- Card: `pk-card` > `pk-card-header` > (`pk-card-title`, `pk-card-desc`), then `pk-card-body`, optional `pk-card-footer`.
- KPI tile: `pk-stat` > (`pk-stat-label`, `pk-stat-value`, optional `pk-stat-delta up`/`pk-stat-delta down`). Use these in a `pk-grid` for summary rows.
- Button: `pk-btn` PLUS one variant — `pk-btn-primary`, `pk-btn-secondary`, `pk-btn-outline`, `pk-btn-ghost`, `pk-btn-destructive`. Optional size: `pk-btn-sm`, `pk-btn-lg`, `pk-btn-icon`. Hover/disabled/focus states are handled for you. One primary button per view; everything else outline or ghost.
- Forms: wrap each control in `pk-field` > `pk-label` + control. Controls: `pk-input`, `pk-select`, `pk-textarea`, `pk-checkbox`, `pk-radio`. Add class `error` to a control plus a `pk-error` message for validation. `pk-hint` for help text.
- Table: `<div class="pk-table-wrap"><table class="pk-table">` — gives a bordered, rounded, scrollable container with a sticky header. Add class `num` to numeric `<th>`/`<td>` to right-align with tabular figures. Add `pk-compact` to the table for dense data.
- Badge: `pk-badge` plus `pk-badge-success` / `pk-badge-warning` / `pk-badge-destructive` / `pk-badge-info` / `pk-badge-secondary` / `pk-badge-outline`. Use for statuses.
- Loading: `pk-skeleton` (plus `pk-skeleton-text` / `pk-skeleton-title`) — grey shimmer placeholders.
- Empty: `pk-empty` > (`pk-empty-icon` wrapping an inline SVG, `pk-empty-title`, `pk-empty-desc`, then a `pk-btn`).
- Feedback: `pk-alert` plus `pk-alert-error` / `pk-alert-success`. `pk-divider` for a horizontal rule.

REQUIRED STATES — a page that only handles the happy path looks unfinished. Every view that loads data must handle all three:
1. Loading: render `pk-skeleton` placeholders shaped like the real content (e.g. 5 skeleton table rows). NEVER a spinner, and never a bare "Loading..." string.
2. Empty (zero rows): render a `pk-empty` block with an inline SVG icon, a short title, one explanatory sentence, and — where it makes sense — a primary action button.
3. Error: catch the failure and render a `pk-alert pk-alert-error` with the message. Never leave the view blank.

LAYOUT RULES:
- Outermost element gets `pk-page`. Inside it, lead with a `pk-toolbar` holding a `pk-h1` title and any primary actions. The app shell does NOT print a heading above an AI-built page, so this title is the only one the user sees — always include it, and make it the page's real name rather than a generic word like "Dashboard".
- All spacing in multiples of 4px (4/8/12/16/24/32). Do not invent 5px or 13px gaps.
- Group related content in `pk-card`. Do not stack bare unframed content directly on the page background.
- Summary numbers go in a `pk-grid` of `pk-stat` tiles ABOVE the detail table, not below it.
- The page must stay usable at 480px wide; the injected CSS already collapses `pk-grid` and `pk-toolbar` at that size, so just avoid fixed pixel widths.

COLOR — the theme is injected; never hardcode a color:
- Use var(--pk-background), var(--pk-foreground), var(--pk-surface), var(--pk-card), var(--pk-card-foreground), var(--pk-primary), var(--pk-primary-foreground), var(--pk-secondary), var(--pk-muted), var(--pk-muted-foreground), var(--pk-accent), var(--pk-border), var(--pk-destructive), var(--pk-success), var(--pk-warning), var(--pk-info), var(--pk-radius), var(--pk-shadow-sm), var(--pk-shadow-md), var(--pk-shadow-lg).
- READ those tokens; NEVER DECLARE ONE. A `--pk-` name may appear in your CSS only inside `var(...)`. Writing `--pk-card: #1e293b` — on `:root`, on your page wrapper, in any rule at all — silently repoints the entire injected design system at your own palette: every `pk-*` class keeps working but stops following the app theme, so the page looks theme-aware while being locked to one scheme. This is the single most common way a generated page ends up ignoring the theme, and it is never the right move.
- Do not set `background` or `color` on `html` or `body` either. The reset already paints both from the theme; overriding them pins the backdrop in all 12 themes.
- The app ships 12 themes, six of them dark. A hardcoded `#fff` or `#333` becomes unreadable the moment the user switches theme. In particular, never choose a dark palette of your own because the page's subject sounds like an operations, monitoring or NOC screen — light or dark is the user's theme setting, not a styling decision this page gets to make.
- In JS, read colors via `await Pike.theme()` / `window.__pikeTheme`, and listen for `window.addEventListener('pike:themechange', e => e.detail)` to recolor charts on theme switch.
- If the request names specific brand colors, declare your OWN variables for them (e.g. `--ops-accent: #f97316`) and use those where they are asked for. Deliver a custom color by adding a variable, never by overwriting a `--pk-` token.

MAPS — Leaflet is injected for you, and the basemap comes from `Pike.basemap()`:
- Put `pk-map` on the map container (`<div id="map" class="pk-map"></div>`). That class is BOTH the styling hook and the trigger: the frame only loads Leaflet when the page mentions `pk-map` or calls `L.map(`, so without it `L` is undefined.
- `pk-map` already sets a height, a border and themed controls/popups. A Leaflet container with no height collapses to nothing, so do not strip it — override the height only if the request asks for a specific size.
- NEVER hardcode a tile URL. Ask for the app's basemap — it already matches the current theme, and its key (if the provider needs one) is held by the backend, not by your page:
  `const bm = await Pike.basemap();`
  `L.tileLayer(bm.url, {{ maxZoom: bm.maxZoom, attribution: bm.attribution }}).addTo(map);`
  Swap the layer on `pike:themechange` (call `Pike.basemap()` again and replace it) the same way you recolor charts.
- Prefer `L.circleMarker([lat, lng], {{ radius: 6, color: theme.primary, fillColor: theme.primary, fillOpacity: 0.7 }})` over the default pin — it takes the theme colors and needs no icon image. Bind detail with `.bindPopup(...)`.
- Fit the view to the data (`map.fitBounds(L.latLngBounds(points), {{ padding: [24, 24] }})`) instead of hardcoding a center and zoom, and skip records whose lat/lng are null.
- If the records have no coordinate fields, say so in a `pk-empty` block — do not geocode addresses, there is no geocoding service available.

NEVER DO THESE (each one makes the page look a decade old):
- A bare `<table>` with `border: 1px solid` grid lines on every cell. Use `pk-table` — horizontal rules only.
- A native unstyled `<select>`, `<input>` or `<button>`. Always apply the `pk-*` class.
- Hardcoded hex/rgb colors, a hardcoded font-family, or any declaration of a `--pk-` variable (see COLOR — read them, never set them).
- Emoji as interface icons (✅📊🔍). Use small inline SVGs with `stroke="currentColor"`, `fill="none"`, `stroke-width="1.5"`, sized 16-20px.
- `alert()` / `confirm()` — they are silently ignored in the sandbox. Use `pk-alert` and inline two-step confirms.
- Dense walls of text, full-width paragraphs, or `<br>` for spacing.
- A Google Maps / Mapbox / Google Charts embed, or any other third-party service you call with an API key of your own. The page runs in a null-origin sandbox with no keys and no way to ask for one, so the embed renders as a grey box with a "for development purposes only" watermark or an outright key prompt. For a map, use Leaflet with `Pike.basemap()` as described under MAPS — the platform holds the key and proxies the tiles.
"""

# Appended for the `section` variant. A Section renders inside a host page's
# widget card, which already supplies the framing AND prints the section's name —
# so the page wrapper and the leading `pk-h1` from LAYOUT RULES would double both
# the padding and the title. Written as an override block rather than a second
# copy of the constraints so the two can't drift apart.
_SECTION_OVERRIDES = """

SECTION MODE — THESE RULES SUPERSEDE THE LAYOUT RULES ABOVE. You are building a SECTION: a reusable block embedded inside a host page, not a standalone page.
- Outermost element gets `pk-embed`, NOT `pk-page`. A section fills the WIDTH of the card it sits in — no max-width, no centering, no page padding. Its HEIGHT works the other way round: the card sizes itself to you, so end where your content ends.
- NEVER emit a page title. The widget frame around you already shows the section's name, so a leading `pk-h1` prints it twice. Start straight at the content.
- Use a `pk-toolbar` only when you need action buttons or a filter row, and leave its title slot empty. A `pk-h2`/`pk-h3` labelling a sub-area inside the section is fine.
- Keep it compact — a section shares its page with other widgets, and the card is exactly as tall as your content, so every pixel of padding shows as white space. Outer padding at most 8-12px, no empty spacer elements, no fixed heights on the outer element, no margins above your first line or below your last. A status banner or a row of buttons is ONE line tall. NEVER size anything by the viewport: no `100vh`, `vh`, `svh`, `dvh`, or `min-height` in viewport units. The host card measures your content and becomes that tall, so a viewport-relative height is self-referential — it measures the box you are already in, and the card settles at whatever it happened to boot with instead of fitting you. Give heights in px/rem, or let the content size itself.
- You receive the navigation params of the HOST PAGE you sit on, read exactly as a page reads its own: `var p = Pike.params(); if (p.record) { /* load that row */ }`. A grid, kanban or calendar that drills into your host page with a record id hands it to you this way — that is how a master list on one page feeds a detail section on another.
- NEVER try to recover a record id from `parent.location`, `document.referrer`, `window.location.search`, or the iframe's own `src`. You run in a null-origin sandbox, so all four are empty or throw — every time, not occasionally. `Pike.params()` is the only transport that exists.
- ALWAYS render a usable empty state when the param you wanted is absent — a short prompt, or your own picker. Your page can be opened straight from the nav with no drill-down, and a section that only ever shows a spinner in that case looks broken.
"""


# Appended for the `shell` variant. A Shell is the published portal's chrome:
# one page rendered as a fixed band above (or beside) EVERY other page, so it
# must behave like a toolbar, not like a page — no page padding, no viewport
# heights, no content of its own. Its whole job is navigation, which it drives
# over the Pike bridge the portal already exposes.
_SHELL_OVERRIDES = """

SHELL MODE — THESE RULES SUPERSEDE THE LAYOUT RULES ABOVE. You are building the published portal's SHELL: a strip of chrome (a header bar or a side rail) drawn around every other page in the app. It is a frame, not a destination.
- Outermost element gets `pk-embed`, NOT `pk-page`. Fill the band exactly: `height: 100%`, no max-width, no centering, no page padding beyond 8-12px.
- NEVER use `100vh`, `min-height`, or any viewport unit. The band's size is fixed by the app's settings; anything taller just gets clipped.
- NEVER render page content — no data tables, no stat tiles, no forms. The user's actual page renders BELOW (or beside) you. Your content is the app's brand and its navigation, nothing else.
- Lay out horizontally for a top band (a `pk-row` with the brand on the left, `pk-spacer`, then the nav) and vertically for a left rail.
- NAVIGATION IS YOUR JOB. On load, call `Pike.listPages()` once — it returns `[{ id, name }]` for the portal's published, visible pages, with the shell itself already excluded — and render one control per page.
- Move between pages with `Pike.navigate(page.id)` on click. NEVER an `<a href>`: the shell runs in a null-origin sandbox, so a link either does nothing or breaks out of the portal. Use `<button class="pk-btn pk-btn-ghost pk-btn-sm">`.
- Mark the active page. The portal tells you which one it is:
    Pike.subscribe('pike:page', function (p) { /* p = { id, name, canBack } — highlight the matching control */ });
  Subscribe BEFORE you first call listPages: the portal emits the current page as soon as you are ready, and again on every navigation. `p.id` is null when no page is open.
- DON'T draw a back button unless the user asks for one. The portal renders a breadcrumb BELOW your band — under the shell, above the page — so a user who drills into a record already has a way out, and a second control beside it is noise. If the user does ask, `p.canBack` on the same event says when it is live:
    Pike.subscribe('pike:page', function (p) { backBtn.style.visibility = p.canBack ? 'visible' : 'hidden'; });
    backBtn.onclick = function () { Pike.back(); };
  Use `visibility` (or `disabled`), not `display: none` — the band's layout must not jump every time the control comes and goes. NEVER `history.back()` or an `<a href>`: the shell is a null-origin sandbox and both break out of the portal.
- The shell is never reloaded when the user navigates, so any state you hold (an open menu, a search box) survives — but that also means you must react to `pike:page` rather than re-reading anything on load.
- Keep it to one row/column that still works at 390px wide: let the nav scroll horizontally (`overflow-x: auto`) rather than wrap, since there is no room to grow.
"""


# Appended for the `import` variant: a page rebuilt from an HTML app the user
# attached (see `html_app_import`). The user's ask is "the same app, on live
# data", so the app's own look wins over the design system — a restyle into
# pk-* components is exactly the result they don't want. The page starts as the
# app's original code, so edit blocks keep everything they don't touch verbatim.
_IMPORT_OVERRIDES = """

IMPORT MODE — THESE RULES SUPERSEDE THE DESIGN SYSTEM, COLOR and LAYOUT RULES ABOVE. The CURRENT page is an existing app the user built elsewhere and attached; your job is to make it run on live Pike data while it looks and behaves EXACTLY as before.
- PRESERVE its markup, CSS, fonts, colors and behaviour as they are. Do NOT convert it to pk-* classes, do NOT swap its colors for var(--pk-*), do NOT add a pk-page wrapper or a title, do NOT tidy, reformat or "improve" code you are not required to change. Its own font <link> tags may stay.
- Its embedded data was removed: each `/*PIKE_DATASET:NAME*/[]` placeholder marks where a data literal stood. Per DATA BINDINGS, load those rows with `await Pike.queryAll(table)` and map every row back to the ORIGINAL keys and value formats (e.g. a 0/1 flag stored as a boolean becomes 0/1 again, a date-time shown as 'YYYY-MM-DD HH:mm' keeps that text form), so the existing code keeps working unchanged.
- Loading is async, while the original code ran synchronously at the top level. Make the smallest change that works: keep the dataset variable (declare it with `let` if it was `const`), assign the mapped rows to it, and run the code that USED it — the top-level setup and the initial render — from an async init after the data arrives. Functions referenced from inline handlers (onclick="…") must stay global. Show a brief loading state, and a readable message if loading fails.
- Replace only what cannot work in the sandbox: `<a download>`/blob downloads → `Pike.downloadContent(text, filename, mimeType)`; localStorage/sessionStorage → in-memory variables; alert/confirm/prompt → an in-page message; fetch/XHR → Pike calls. Remove any CDN <script> tag for Chart.js — `Chart` is provided.
- Prefer targeted edit blocks: only the lines above should change.

ADOPTING THE APP THEME — the one exception to preserving its colors. When the INSTRUCTION asks for the app's theme (the KBase / Pike / app / standard / default theme, "match the app", "follow light/dark mode"), move the page ONTO the theme while keeping its layout:
- Replace every hardcoded color (backgrounds, text, borders, accents, status colors, shadows) with the closest var(--pk-*) token from the COLOR rules — a dark panel → var(--pk-card), its text → var(--pk-card-foreground), muted text → var(--pk-muted-foreground), lines → var(--pk-border), the accent → var(--pk-primary), red/green/amber status → var(--pk-destructive)/var(--pk-success)/var(--pk-warning). If the app defines its own palette variables (e.g. `--amber`), repoint those variables at the tokens rather than editing every use.
- Remove background/color from html and body, and drop custom font-family declarations so the theme font applies — except where the original used a monospace font (codes, ids), which becomes the `pk-mono` class.
- Charts: take colors from `Pike.theme()` / `window.__pikeTheme` instead of literals, and re-render on `window.addEventListener('pike:themechange', …)`.
- Keep the layout, spacing, structure, behaviour and data wiring unchanged.
- Once the page uses var(--pk-*) colors, any later change keeps using them — never reintroduce hardcoded colors.
"""


def _constraints(variant: str) -> str:
    """The system constraints for a page, an embedded section, a portal shell or
    a page rebuilt from an imported HTML app."""
    if variant == "section":
        return _CONSTRAINTS + _SECTION_OVERRIDES
    if variant == "shell":
        return _CONSTRAINTS + _SHELL_OVERRIDES
    if variant == "import":
        return _CONSTRAINTS + _IMPORT_OVERRIDES
    return _CONSTRAINTS


# Used for a first build (no existing page) and as the refine fallback: emit all
# three sections in full.
_FULL_OUTPUT_FORMAT = f"""

OUTPUT FORMAT — output ONLY the three sections below, each introduced by its exact marker line, with NO prose, NO JSON, NO markdown fences. Emit raw code (do not escape quotes or newlines):
{M_HTML}
...body inner markup...
{M_CSS}
...stylesheet...
{M_JS}
...script...

The {M_JS} section runs to the END of your reply. There is no closing marker — do NOT invent one ({M_JS[:-3]}-END>>> and the like do not exist), and write NOTHING after the script: no sign-off, no summary, no "Let me know if...". Anything you add there is saved as part of the script and makes it a SyntaxError, which stops the browser running ANY of it — the page then renders as an empty shell with no visible clue why.
"""

# Edit markers — refine emits targeted search/replace blocks instead of the full
# page, so output scales with the change, not the page size.
M_EDIT = "<<<PIKE:EDIT"          # full opener is: <<<PIKE:EDIT target=html|css|js>>>
M_SEARCH = "<<<<<<< SEARCH"
M_DIVIDER = "======="
M_REPLACE = ">>>>>>> REPLACE"

# Used when refining an existing page: emit only the regions that change.
_EDIT_OUTPUT_FORMAT = f"""

OUTPUT FORMAT — you are EDITING the existing page shown below. Output ONLY targeted edit blocks, NO prose, NO JSON, NO markdown fences. Each block edits ONE file (html, css, or js) and has this exact shape:
{M_EDIT} target=js>>>
{M_SEARCH}
<exact lines from the current file to find — copied VERBATIM, including indentation>
{M_DIVIDER}
<the replacement lines>
{M_REPLACE}

Rules for edit blocks:
- The SEARCH text must be an EXACT, character-for-character substring of the current file (right whitespace/indentation), so it can be found and replaced. Do NOT paraphrase it.
- Keep each SEARCH block as small as possible while still being unique in the file — include just enough surrounding lines to match exactly one location.
- To INSERT new code, SEARCH for an existing anchor line and REPLACE it with itself plus the new lines.
- To DELETE code, make the REPLACE section empty.
- Emit as many edit blocks as needed, across any of the three files. `target` must be one of: html, css, js.
- Change ONLY what the instruction requires — leave all other code untouched (do not reformat or rename unrelated code).
- If the change is so large that targeted edits don't make sense (e.g. a full redesign), output `{M_EDIT} target=full>>>` on its own line, then fall back to the three full sections ({M_HTML} / {M_CSS} / {M_JS}).
"""

# Kept for backward compatibility (first-build path).
_SYSTEM_PROMPT = _CONSTRAINTS + _FULL_OUTPUT_FORMAT

import re as _re

# Matches lines that are plain numbered-list items: "1. Some text" or "- Some text"
_PLAIN_LINE_RE = _re.compile(r'^\s*(\d+[\.\)]\s+\S|\-\s+\S)')

# Matches lines that are definitely code / markers — used to discard
_CODE_LINE_RE = _re.compile(
    r'(<<<|>>>|PIKE:|SEARCH|REPLACE'
    r'|<[a-zA-Z/!]'          # HTML tags
    r'|\{|\}'                 # CSS/JS braces
    r'|^\s*[\.\#\*][\w\-]'   # CSS selectors
    r'|:\s*(var\(|[0-9]+px|flex|block|none|inherit)'  # CSS values
    r'|^\s*/[\*/]'            # JS/CSS comments
    r')',
    _re.MULTILINE,
)


# A line that opens a PIKE delimiter. Used by `parse_sections` to cut a section
# at a marker the model invented. Only ever matches INSIDE an already-delimited
# body — the real markers are consumed as section boundaries before this runs —
# so a hit means the model emitted something the protocol does not define. Real
# page code never starts a line with `<<<PIKE:`.
_STRAY_MARKER_RE = _re.compile(r'^[ \t]*<<<[ \t]*PIKE:', _re.MULTILINE)


def _extract_plan_lines(raw: str) -> str:
    """Return only the plain-English numbered/bulleted lines from raw model output.

    Strategy:
    1. Keep lines that look like numbered/bulleted list items.
    2. If fewer than 2 survive, fall back to keeping any line that has no code markers.
    3. Always strip blank lines at the edges.
    """
    lines = raw.splitlines()

    # Pass 1: prefer explicitly numbered/bulleted lines
    plain = [ln for ln in lines if _PLAIN_LINE_RE.match(ln) and not _CODE_LINE_RE.search(ln)]
    if len(plain) >= 2:
        return '\n'.join(plain).strip()

    # Pass 2: keep anything that isn't obviously code
    plain = [ln for ln in lines if ln.strip() and not _CODE_LINE_RE.search(ln)]
    return '\n'.join(plain).strip()


def _raise_if_truncated(stop_reason: str | None, *, app_id: str, variant: str) -> None:
    """Refuse to persist output the model never finished writing.

    `parse_sections` tolerates partial output on purpose — the live preview needs
    to render whatever has streamed so far. But a page saved mid-statement is a
    SyntaxError, so the browser executes NONE of the script: the page renders as
    a dead skeleton with no error anyone would connect back to generation, and
    every refine round regenerates into the same ceiling. Failing the save leaves
    the previous content in place, which is always the better of the two.
    """
    if stop_reason != "max_tokens":
        return
    logger.warning("custom_page: generation hit the output cap",
                   app_id=app_id, variant=variant, max_tokens=MAX_TOKENS)
    raise PikeException(
        code="GENERATION_TRUNCATED",
        message=("The generated page ran past the output limit and was cut off, so it "
                 "was not saved — a half-written page doesn't run at all. Ask for a "
                 "smaller page, or build it up over a few refinements."),
        status_code=502,
    )


class CustomPageService:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def _builder_model(self, app_id: str) -> str | None:
        """The App Builder's per-app model choice — pages and sections are
        built with the model picked in the builder, not the provider default."""
        if self.db is None:
            return None
        return await builder_model_override(self.db, app_id)

    async def _prepare(
        self, *, app_id: str, actor_id: str | None, prompt: str,
        current_content: dict[str, Any] | None, force_full: bool = False,
        variant: str = "page", target_id: str | None = None,
    ) -> tuple[LLM, str, str]:
        """Validate, resolve the provider, build (system, user) message text.

        `force_full` forces the full-section output format even when editing an
        existing page — used by the refine fallback after an edit block fails to
        apply.

        `variant` is "page" (standalone, draws its own title), "section"
        (embedded in a host page's widget card, must not), "shell" (the
        published portal's chrome band, which frames the others) or "import"
        (an attached HTML app kept in its own style, rewired to live data).
        """
        prompt = (prompt or "").strip()
        if not prompt:
            raise PikeException(code="EMPTY_PROMPT", message="Describe the page you want to build.", status_code=400)

        llm = await resolve_llm(
            self.db, app_id, code="ANTHROPIC_NOT_CONFIGURED", status_code=500,
        )

        schema_text = await self._schema_summary(app_id, actor_id)

        edit_mode = _has_page(current_content) and not force_full
        # Refining an existing page → ask for targeted edit blocks (cheaper, no
        # collateral rewrites). First build (or fallback) → ask for full sections.
        output_format = _EDIT_OUTPUT_FORMAT if edit_mode else _FULL_OUTPUT_FORMAT
        system = (
            f"{_constraints(variant)}{output_format}\n\n"
            f"SCHEMA (tables and queryable fields in this app):\n{schema_text}"
        )

        if _has_page(current_content):
            verb = (
                "Apply the instruction by emitting targeted edit blocks."
                if edit_mode else
                "Apply the instruction and output the FULL updated page in the section format."
            )
            # What the page actually did last time it ran, if the browser told
            # us. Without this the model is refining blind: every failure looks
            # the same to it, so it rewrites working logic as often as it fixes
            # the real fault.
            diagnostics = page_diagnostics.prompt_block(app_id, target_id)
            user = (
                f"Here is the CURRENT page. {verb}\n"
                f"{M_HTML}\n{current_content.get('html', '')}\n{M_CSS}\n{current_content.get('css', '')}\n"
                f"{M_JS}\n{current_content.get('js', '')}"
                f"{diagnostics}\n\nINSTRUCTION:\n{prompt}"
            )
        else:
            user = f"Build this page:\n{prompt}"
        return llm, system, user

    async def _call(
        self, *, llm: LLM, system: str, user: str, attachments: list[dict[str, Any]] | None, app_id: str,
        variant: str = "page",
    ) -> str:
        """One buffered model call. Returns the concatenated text output."""
        client = llm.client
        # Attached images (e.g. a mockup) become extra content blocks; betas are
        # only set when a file exceeded the inline cap and went via the Files API.
        content, betas = await build_content_with_attachments(
            user, attachments, llm=llm, db=self.db, app_id=app_id,
        )
        kwargs = dict(model=llm.model_for(SMART, override=await self._builder_model(app_id)), max_tokens=MAX_TOKENS, system=system,
                      messages=[{"role": "user", "content": content}])
        try:
            if betas:
                resp = await client.beta.messages.create(betas=betas, **kwargs)
            else:
                resp = await client.messages.create(**kwargs)
        except PikeException:
            # Already a typed, user-readable provider error (bad key, unknown
            # deployment) — don't bury it under a generic failure message.
            raise
        except Exception as exc:
            logger.warning("custom_page: model call failed",
                           provider=llm.name, error=str(exc), app_id=app_id)
            raise PikeException(code="GENERATION_FAILED", message=f"Page generation failed: {exc}", status_code=502)

        _raise_if_truncated(getattr(resp, "stop_reason", None), app_id=app_id, variant=variant)
        return "".join(getattr(b, "text", "") for b in resp.content if getattr(b, "type", None) == "text")

    async def generate(
        self, *, app_id: str, actor_id: str | None, prompt: str,
        current_content: dict[str, Any] | None = None, attachments: list[dict[str, Any]] | None = None,
        variant: str = "page", target_id: str | None = None,
    ) -> dict[str, str]:
        """Buffered generation. Returns {html, css, js}.

        First build → full page. Refine → targeted edit blocks applied onto the
        current page, falling back to a full rewrite if a block can't be applied.
        """
        llm, system, user = await self._prepare(
            app_id=app_id, actor_id=actor_id, prompt=prompt, current_content=current_content,
            variant=variant, target_id=target_id,
        )
        text = await self._call(llm=llm, system=system, user=user, attachments=attachments,
                                app_id=app_id, variant=variant)
        if not _has_page(current_content):
            return parse_sections(text)
        return await self.finalize_refine(
            app_id=app_id, actor_id=actor_id, prompt=prompt,
            current_content=current_content, attachments=attachments, text=text,
            variant=variant, target_id=target_id,
        )

    async def finalize_refine(
        self, *, app_id: str, actor_id: str | None, prompt: str,
        current_content: dict[str, Any], attachments: list[dict[str, Any]] | None, text: str,
        variant: str = "page", target_id: str | None = None,
    ) -> dict[str, str]:
        """Apply edit blocks from `text` onto `current_content`. If an edit can't
        be applied cleanly (or the model bailed to full output), re-generate the
        whole page and parse it as full sections — the full-rewrite fallback."""
        try:
            return apply_edits(current_content, text)
        except EditApplyError as exc:
            logger.info(
                "custom_page: edit apply failed, falling back to full rewrite",
                error=str(exc), app_id=app_id,
            )
            llm, system, user = await self._prepare(
                app_id=app_id, actor_id=actor_id, prompt=prompt,
                current_content=current_content, force_full=True, variant=variant,
                target_id=target_id,
            )
            text = await self._call(llm=llm, system=system, user=user, attachments=attachments,
                                    app_id=app_id, variant=variant)
            return parse_sections(text)

    async def stream_generate(
        self, *, app_id: str, actor_id: str | None, prompt: str,
        current_content: dict[str, Any] | None = None, attachments: list[dict[str, Any]] | None = None,
        max_tokens: int = 0, variant: str = "page", target_id: str | None = None,
    ) -> AsyncIterator[str]:
        """Yield raw text deltas as the model writes the page. The caller
        accumulates the full text and calls `parse_sections` (first build) or
        `finalize_refine` (refine) to persist.

        Raises `GENERATION_TRUNCATED` *after* the last delta if the model ran out
        of output budget. The preview the user watched is fine to look at; it is
        only unsafe to save, and raising here is what stops the caller reaching
        its persist step."""
        llm, system, user = await self._prepare(
            app_id=app_id, actor_id=actor_id, prompt=prompt, current_content=current_content,
            variant=variant, target_id=target_id,
        )
        effective_max = max_tokens if max_tokens > 0 else MAX_TOKENS
        client = llm.client
        content, betas = await build_content_with_attachments(
            user, attachments, llm=llm, db=self.db, app_id=app_id,
        )
        kwargs = dict(model=llm.model_for(SMART, override=await self._builder_model(app_id)), max_tokens=effective_max, system=system,
                      messages=[{"role": "user", "content": content}])
        stream_cm = client.beta.messages.stream(betas=betas, **kwargs) if betas else client.messages.stream(**kwargs)
        async with stream_cm as stream:
            async for delta in stream.text_stream:
                if delta:
                    yield delta
            final = await stream.get_final_message()
        _raise_if_truncated(getattr(final, "stop_reason", None), app_id=app_id, variant=variant)

    async def stream_plan(
        self, *, app_id: str, actor_id: str | None, prompt: str,
        current_content: dict[str, Any] | None = None, attachments: list[dict[str, Any]] | None = None,
        max_tokens: int = 0,
    ) -> AsyncIterator[str]:
        """Yield a plain-text plan of what the AI would build, without generating
        any code. Used for the plan/consent flow — the frontend streams this text
        into a consent card, then re-invokes with plan_only=False to actually build."""
        prompt = (prompt or "").strip()
        if not prompt:
            raise PikeException(code="EMPTY_PROMPT", message="Describe the page you want to build.", status_code=400)

        llm = await resolve_llm(
            self.db, app_id, code="ANTHROPIC_NOT_CONFIGURED", status_code=500,
        )

        schema_text = await self._schema_summary(app_id, actor_id)
        is_refine = _has_page(current_content)

        system = (
            "You are a product manager writing a brief, plain-English summary for a business user.\n"
            f"The app has these data tables:\n{schema_text}\n\n"
            "You must describe what the user will see on screen in simple, jargon-free language. "
            "Think of it as bullet points in a product spec, not technical documentation."
        )

        if is_refine:
            user = (
                f"The user asked: \"{prompt}\"\n\n"
                f"Describe in 3–5 numbered bullet points what will visually change on screen. "
                f"Example format:\n"
                f"1. The header colour will update to match the app theme\n"
                f"2. A new filter bar will appear above the table\n"
                f"3. Each row will show a status badge in green, amber, or red\n\n"
                f"Write your bullet points now (plain English, no code, no HTML):"
            )
        else:
            user = (
                f"The user asked: \"{prompt}\"\n\n"
                f"Describe in 3–5 numbered bullet points what will appear on screen. "
                f"Example format:\n"
                f"1. A summary card showing the total number of Orders\n"
                f"2. A bar chart comparing order totals by category\n"
                f"3. A table listing the 10 most recent Orders with date and status\n\n"
                f"Write your bullet points now (plain English, no code, no HTML):"
            )

        # Collect the full response before yielding anything — streaming deltas
        # arrive as tiny fragments (sometimes just "<" or "<<<") so per-delta
        # filtering never catches complete lines. We buffer the whole reply, strip
        # any code that leaked through, then yield the cleaned text in one shot.
        effective_max = min(max_tokens if max_tokens > 0 else 512, 512)
        client = llm.client
        messages = [
            {"role": "user", "content": user},
            # Prefill forces Claude to continue plain text — it cannot open a code
            # block mid-sentence.
            {"role": "assistant", "content": "Here is what you will see on screen:\n\n1."},
        ]
        kwargs = dict(model=llm.model_for(FAST), max_tokens=effective_max, system=system,
                      messages=messages)
        buf: list[str] = ["Here is what you will see on screen:\n\n1."]
        async with client.messages.stream(**kwargs) as stream:
            async for delta in stream.text_stream:
                if delta:
                    buf.append(delta)
        raw = "".join(buf)
        yield _extract_plan_lines(raw) or raw

    async def _schema_summary(self, app_id: str, actor_id: str | None) -> str:
        """Compact, generation-oriented schema text (tables + non-system fields).

        Reuses the registered `ai_builder.inspect_schema` handler so the summary
        always matches what the builder agent sees.
        """
        from app.system_tools.builder_handlers import inspect_schema

        try:
            snap = await inspect_schema(db=self.db, app_id=app_id, actor_id=actor_id, input_data={})
        except Exception as exc:
            logger.warning("custom_page: schema inspect failed", error=str(exc), app_id=app_id)
            return "(schema unavailable)"

        lines: list[str] = []
        def _describe(f: dict) -> str:
            bits = [f["field_type"]]
            if f.get("links_to"):
                bits.append(f"link → {f['links_to']}" + (f" shows {f['shows']}" if f.get("shows") else ""))
            if f.get("fills"):
                bits.append("server fills " + ", ".join(f"{s}→{t}" for s, t in f["fills"].items()))
            if f.get("default"):
                bits.append(f"default {f['default']}")
            return f"{f['name']} ({'; '.join(bits)})"

        for t in snap.get("tables", []):
            fields = [_describe(f) for f in t.get("fields", []) if not f.get("is_system")]
            lines.append(f"- {t['name']}: {', '.join(fields) if fields else '(no user fields)'}")
        return "\n".join(lines) if lines else "(no tables yet)"


def parse_sections(text: str) -> dict[str, str]:
    """Split the delimited model output into {html, css, js}. Tolerates partial
    output (missing trailing sections), stray markdown fences, and delimiters the
    model invented (see `_STRAY_MARKER_RE`)."""
    raw = (text or "").replace("```html", "").replace("```css", "").replace("```js", "").replace("```javascript", "").replace("```", "")

    def _between(start: str, ends: list[str]) -> str:
        i = raw.find(start)
        if i == -1:
            return ""
        i += len(start)
        end = len(raw)
        for e in ends:
            j = raw.find(e, i)
            if j != -1:
                end = min(end, j)
        body = raw[i:end]
        # Drop an invented delimiter and anything after it. This matters most for
        # JS: it is the LAST section, so it has no following marker to stop at
        # and `ends` is empty — the slice runs to end-of-text and swallows
        # whatever the model appended. A closing marker it made up
        # (`<<<PIKE:JS-END>>>`) or a trailing sign-off then lands INSIDE the
        # saved script, and a SyntaxError means the browser runs none of it: the
        # page renders its skeleton, never populates, and nothing in the UI
        # points back at generation. Observed in the wild, which is why this is a
        # parser guard and not only a prompt rule.
        m = _STRAY_MARKER_RE.search(body)
        if m:
            body = body[:m.start()]
        return body.strip("\n")

    html = _between(M_HTML, [M_CSS, M_JS])
    css = _between(M_CSS, [M_JS])
    js = _between(M_JS, [])
    # If the model ignored the format entirely, treat the whole thing as HTML.
    if not (html or css or js):
        html = raw.strip()
    return {"html": html, "css": css, "js": js}


def _has_page(content: dict[str, Any] | None) -> bool:
    """True when there's existing page code to refine (any non-empty section)."""
    return bool(content and (content.get("html") or content.get("css") or content.get("js")))


class EditApplyError(Exception):
    """An edit block could not be applied to the current page — signals the
    caller to fall back to a full rewrite."""


def parse_edits(text: str) -> list[dict[str, str]]:
    """Parse the refine output into a list of {target, search, replace} blocks.

    Tolerates stray markdown fences. Raises EditApplyError if the model bailed
    to full output (`target=full`) or produced no usable edit blocks."""
    raw = (text or "").replace("```html", "").replace("```css", "").replace("```js", "").replace("```javascript", "").replace("```", "")

    if f"{M_EDIT} target=full" in raw:
        raise EditApplyError("model chose full-rewrite output")

    edits: list[dict[str, str]] = []
    pos = 0
    while True:
        start = raw.find(M_EDIT, pos)
        if start == -1:
            break
        header_end = raw.find(">>>", start)
        if header_end == -1:
            break
        header = raw[start + len(M_EDIT):header_end]
        target = header.split("target=", 1)[-1].strip() if "target=" in header else ""

        s_marker = raw.find(M_SEARCH, header_end)
        div = raw.find(M_DIVIDER, s_marker) if s_marker != -1 else -1
        r_marker = raw.find(M_REPLACE, div) if div != -1 else -1
        if s_marker == -1 or div == -1 or r_marker == -1 or target not in ("html", "css", "js"):
            # Malformed block — skip past this opener and keep scanning.
            pos = header_end + 3
            continue

        search = raw[s_marker + len(M_SEARCH):div].strip("\n")
        replace = raw[div + len(M_DIVIDER):r_marker].strip("\n")
        edits.append({"target": target, "search": search, "replace": replace})
        pos = r_marker + len(M_REPLACE)

    if not edits:
        raise EditApplyError("no usable edit blocks in model output")
    return edits


def apply_edits(current: dict[str, Any], text: str) -> dict[str, str]:
    """Apply parsed search/replace edit blocks onto the current page sections.

    Returns the new {html, css, js, ...non-section keys preserved}. Raises
    EditApplyError if any SEARCH text isn't found exactly (or matches more than
    once) in its target file — the caller then falls back to a full rewrite."""
    result: dict[str, str] = {k: (current.get(k) or "") for k in ("html", "css", "js")}

    for edit in parse_edits(text):
        target, search, replace = edit["target"], edit["search"], edit["replace"]
        source = result[target]
        if not search:
            raise EditApplyError(f"empty SEARCH for {target}")
        count = source.count(search)
        if count == 0:
            raise EditApplyError(f"SEARCH not found in {target}")
        if count > 1:
            raise EditApplyError(f"SEARCH is ambiguous in {target} ({count} matches)")
        result[target] = source.replace(search, replace, 1)

    return result
