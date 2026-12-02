import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { tablesApi } from '@/api/tables'
import { filesApi } from '@/api/files'
import { documentTemplatesApi } from '@/api/documentTemplates'
import { knowledgeBasesApi } from '@/api/knowledgeBases'
import { membersApi } from '@/api/members'
import { usersApi } from '@/api/users'
import { dashboardsApi } from '@/api/reports'
import { workflowsApi } from '@/api/workflows'
import { mapTilesApi } from '@/api/mapTiles'
import { enqueueWrite } from '@/lib/publishedWriteOutbox'
import { offlineWritesAllowed } from '@/lib/offlineRecords'
import { getCachedAttachment } from '@/lib/offlineAttachments'
import { useAuthStore } from '@/store/authStore'
import { buildBlobRef, parseBlobRef } from '@/components/tables/fileAttachmentUtils'
import { FilePreviewModal } from '@/components/tables/FileAttachmentTools'
import { PIKE_PARAMS_MAX_CHARS } from '@/components/custom-page/pikeParams'
import { brokerFanout, brokerRegister, brokerUnregister } from '@/components/custom-page/pikeBroker'
import { encodeNavQuery, ppPayloadSize } from '@/utils/navParams'
import { RecordDetailPanel } from '@/components/records/RecordDetailPanel'
import { recordPagePath } from '@/utils/recordLabels'
import { customPageBaseCss } from '@/components/custom-page/customPageBaseCss'
import { pageDiagnosticsApi, type PageDiagnosticEntry } from '@/api/pageDiagnostics'
import { cn } from '@/utils/cn'
import type { CustomPageContent } from '@/types'

// Pike.navigate() fast-path: a UUID target is a page id and needs no lookup;
// anything else is resolved as a case-insensitive page name (AI-generated
// pages know their sibling pages by name, not UUID).
const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i

// Shape returned by Pike.resolveUsers / Pike.currentUser for a resolved user.
type PikeUserInfo = { id: string; name: string | null; email: string | null }

// One buffer of the double-buffered iframe pair. A 'pending' frame is mounted
// hidden at full size (visibility, not display — layout-measuring JS like
// Leaflet's L.map() needs a real box) and becomes 'live' only when the page
// inside signals ready, so the outgoing page stays painted for the whole boot
// gap. `doc` is captured when the frame is created: the retiring frame keeps
// rendering its old document after the component's srcDoc has moved on.
type FrameDesc = { key: string; doc: string; status: 'live' | 'pending' }

/**
 * Renders an AI-built / hand-authored custom page (full HTML/CSS/JS) inside a
 * SANDBOXED iframe.
 *
 * Security model (see plan): the iframe uses `sandbox="allow-scripts"` WITHOUT
 * `allow-same-origin`, so the page's scripts run but the frame is a null-origin
 * document — it cannot read the parent's localStorage (the JWT), cookies, or
 * DOM, and cannot call the backend directly (CORS blocks a null origin).
 *
 * The only way the page reaches live data is the injected `Pike` SDK, which
 * does postMessage RPC to THIS parent. The parent (which holds the session)
 * services each call through the existing permission-checked record APIs scoped
 * to `appId`, honoring row-level security and field permissions. Writes
 * (create/update/delete) go through the same endpoints AS THE LOGGED-IN USER,
 * so a viewer who lacks create/edit/delete permission simply gets a 403 — the
 * bridge never escalates. The method allow-list below is the on/off switch.
 *
 * Theme-awareness: because the frame is isolated it can't inherit the app's
 * theme. We read the *resolved* design-system tokens from the parent root,
 * inject them as CSS variables (app-style `--primary` triplets + ready-to-use
 * `--pk-*` colors) and a themed base style, and re-push them over postMessage
 * when the app theme changes. Pages get app colors by default but can override
 * any `--pk-*`/base rule (the theme block is injected BEFORE the page's CSS).
 */

// Surface the backend's {"error":{"message"}} body when present — the raw
// axios message ("Request failed with status code 403") tells a page nothing.
function bridgeError(err: unknown, fallback: string): Error {
  const e = err as { response?: { data?: { error?: { message?: string } } }; message?: string }
  return new Error(e?.response?.data?.error?.message ?? e?.message ?? fallback)
}

// True when a write failed because the network was unreachable (no server
// response), so it should be queued in the offline outbox rather than thrown.
function isOfflineError(err: unknown): boolean {
  const e = err as { code?: string; response?: unknown }
  if (e?.response) return false
  return e?.code === 'ERR_NETWORK' || e?.code === 'ECONNABORTED' ||
    (typeof navigator !== 'undefined' && navigator.onLine === false)
}

// Browsers (notably Windows) often report an empty MIME type for .md/.csv/etc.
// file picks; the backend rejects unknown types, so infer from the extension.
const EXT_MIME: Record<string, string> = {
  md: 'text/markdown',
  txt: 'text/plain',
  csv: 'text/csv',
  tsv: 'text/tab-separated-values',
  json: 'application/json',
  pdf: 'application/pdf',
  docx: 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
  xlsx: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
  pptx: 'application/vnd.openxmlformats-officedocument.presentationml.presentation',
}
function guessMimeFromExt(name: string): string {
  const ext = name.split('.').pop()?.toLowerCase() ?? ''
  return EXT_MIME[ext] ?? 'application/octet-stream'
}

// Design-system color tokens forwarded into the page (names match index.css).
const COLOR_TOKENS = [
  'background', 'foreground', 'surface', 'surface-raised', 'card', 'card-foreground',
  'popover', 'popover-foreground', 'primary', 'primary-foreground', 'secondary',
  'secondary-foreground', 'muted', 'muted-foreground', 'accent', 'accent-foreground',
  'destructive', 'destructive-foreground', 'success', 'warning', 'info',
  'border', 'input', 'ring', 'sidebar', 'sidebar-foreground',
]

// Tokens that are already complete CSS values rather than HSL triplets, so they
// must NOT be wrapped in hsl() when forwarded. Keep in sync with index.css.
const RAW_TOKENS = [
  'radius', 'shadow-sm', 'shadow-md', 'shadow-lg',
  'ease-out', 'duration-fast', 'duration-base',
]
const RAW_TOKEN_SET = new Set(RAW_TOKENS)

// Read the active theme's resolved tokens from the parent document root.
function readThemeTokens(): Record<string, string> {
  const cs = getComputedStyle(document.documentElement)
  const out: Record<string, string> = {}
  for (const name of COLOR_TOKENS) {
    const v = cs.getPropertyValue(`--${name}`).trim()
    if (v) out[name] = v // HSL triplet, e.g. "250 84% 64%"
  }
  for (const name of RAW_TOKENS) {
    const v = cs.getPropertyValue(`--${name}`).trim()
    if (v) out[name] = v // complete value, e.g. "0.75rem" or a box-shadow list
  }
  return out
}

// Build the injected theme stylesheet: app-style triplet vars (so
// `hsl(var(--primary))` works exactly like in the app) + resolved `--pk-*`
// colors + a themed, overridable base style.
/** Light or dark, derived from the background token's HSL lightness — so native
 *  UI (scrollbars, form controls, caret) matches the app theme instead of the
 *  OS default, and so a page can pick a matching basemap. The token is an
 *  "H S% L%" triplet; the third value is the lightness. */
function schemeOf(tokens: Record<string, string>): 'light' | 'dark' {
  const bg = tokens.background ?? ''
  const lightness = Number((bg.match(/([\d.]+)%\s*$/) || [])[1] ?? '100')
  return lightness < 50 ? 'dark' : 'light'
}

function themeCss(tokens: Record<string, string>): string {
  const lines: string[] = []
  for (const [name, val] of Object.entries(tokens)) {
    if (RAW_TOKEN_SET.has(name)) {
      // Already a complete CSS value — forward verbatim, no hsl() wrapper.
      lines.push(`--${name}:${val};`)
      lines.push(`--pk-${name}:${val};`)
      continue
    }
    lines.push(`--${name}:${val};`)
    lines.push(`--pk-${name}:hsl(${val});`)
  }
  const scheme = schemeOf(tokens)
  // Absolute origin: the frame is null-origin, so relative /fonts/* URLs are
  // not something we want to depend on resolving.
  const origin = typeof window !== 'undefined' ? window.location.origin : ''
  return `:root{${lines.join('')} color-scheme:${scheme};}`
    + customPageBaseCss(scheme, origin)
}

// JS-facing theme object (resolved colors keyed by friendly name) for Pike.theme().
function themeColors(tokens: Record<string, string>): Record<string, string> {
  const out: Record<string, string> = {}
  for (const [name, val] of Object.entries(tokens)) {
    out[name] = RAW_TOKEN_SET.has(name) ? val : `hsl(${val})`
  }
  // Not a colour, but the one thing a page needs the theme for that a colour
  // can't express: which variant of an external asset to request (a light or
  // dark basemap). Rides the same `pike:themechange` push, so it stays correct
  // across a live theme switch.
  out.scheme = schemeOf(tokens)
  return out
}

// Injected RPC client + theme applier + cross-section event bus. Dependency-free / ES5-ish.
const PIKE_SHIM = `
(function(){
  var _id = 0, _pending = {}, _subs = {};
  window.addEventListener('message', function(e){
    var d = e.data;
    if(!d) return;
    if(d.__pike_theme === true){
      var el = document.getElementById('pike-theme');
      if(el && typeof d.css === 'string') el.textContent = d.css;
      if(d.colors) window.__pikeTheme = d.colors;
      try { window.dispatchEvent(new CustomEvent('pike:themechange', { detail: d.colors })); } catch(_e){}
      return;
    }
    // Cross-section event delivered from the parent broker.
    if(d.__pike_event === true){
      var handlers = _subs[d.event];
      if(handlers) handlers.forEach(function(h){ try{ h(d.payload); }catch(_e){} });
      return;
    }
    if(d.__pike === true && d.dir === 'reply'){
      var p = _pending[d.id]; if(!p) return;
      delete _pending[d.id];
      if(d.error) p.reject(new Error(d.error)); else p.resolve(d.result);
    }
  });
  function call(method, params){
    return new Promise(function(resolve, reject){
      var id = ++_id;
      _pending[id] = { resolve: resolve, reject: reject };
      parent.postMessage({ __pike: true, dir: 'call', id: id, method: method, params: params || {} }, '*');
    });
  }
  window.Pike = {
    listTables: function(){ return call('listTables'); },
    query: function(table, opts){ return call('query', Object.assign({ table: table }, opts || {})); },
    // Every matching row, paged at the records API's 2000-row ceiling.
    queryAll: function(table, opts){
      var size = 2000, rows = [];
      var base = Object.assign({}, opts || {});
      delete base.limit; delete base.offset;
      function page(offset){
        return call('query', Object.assign({}, base, { table: table, limit: size, offset: offset })).then(function(res){
          var items = (res && res.items) || [];
          rows = rows.concat(items);
          if(items.length < size || rows.length >= ((res && res.total) || 0)) return rows;
          return page(offset + size);
        });
      }
      return page(0);
    },
    currentUser: function(){ return call('currentUser'); },
    // Resolve user UUIDs (e.g. record.created_by / updated_by) to { id, name, email }.
    // Returns a map keyed by id; unknown/unresolvable ids map to null.
    resolveUsers: function(ids){ return call('resolveUsers', { ids: ids || [] }); },
    // Names for linked records — a link column holds a record id; this turns
    // ids into what people call them (the linked table's title column, or
    // \`field\`). Returns { id: name }; ids the user can't see are left out.
    // Pike.recordLabels('Customers', rows.map(r => r.customer_id))
    recordLabels: function(table, ids, field){ return call('recordLabels', { table: table, ids: ids || [], field: field || null }); },
    // Writes — execute as the logged-in user; reject if they lack permission.
    createRecord: function(table, data){ return call('createRecord', { table: table, data: data || {} }); },
    updateRecord: function(table, id, data){ return call('updateRecord', { table: table, id: id, data: data || {} }); },
    deleteRecord: function(table, id){ return call('deleteRecord', { table: table, id: id }); },
    // Resolve a pikeblob:{id} reference to a displayable URL (for <img src>).
    resolveFileUrl: function(ref){ return call('resolveFileUrl', { ref: ref }); },
    // Open the platform's file-preview modal (in the parent app, OUTSIDE this
    // sandbox) for a pikeblob: ref. Use this for PDFs: browsers refuse to run
    // the PDF viewer plugin inside sandboxed frames, so an <embed>/<iframe>
    // in the page stays blank — the parent-side modal renders it fine.
    previewFile: function(ref){ return call('previewFile', { ref: ref }); },
    // Upload a File/Blob to app storage -> { id, ref, url, name, contentType, size }.
    // Store 'ref' in an attachment cell; render via Pike.resolveFileUrl(ref).
    // Re-wrap picked files in-memory before crossing the bridge: a disk-backed
    // File cloned out of this process-isolated sandbox hits ERR_ACCESS_DENIED
    // when the parent uploads it (the OS read grant for the picked file
    // belongs to this frame's process, not the parent's).
    uploadFile: function(file, opts){
      var send = function(f){ return call('uploadFile', Object.assign({ file: f }, opts || {})); };
      if (file && typeof file.arrayBuffer === 'function' && typeof File === 'function') {
        var name = file.name || (opts && opts.filename) || 'file';
        return file.arrayBuffer().then(function(buf){
          return send(new File([buf], name, { type: file.type || '' }));
        }).catch(function(){ return send(file); });
      }
      return send(file);
    },
    // Delete a previously-uploaded file by its pikeblob: ref (best-effort cleanup).
    deleteFile: function(ref){ return call('deleteFile', { ref: ref }); },
    // Run a workflow by id or (case-insensitive) name. Runs synchronously and
    // may take several seconds — show a spinner. Resolves to
    // { status, run_id, outputs, error }; rejects (catch it!) when the user's
    // role lacks the workflow Run permission.
    runWorkflow: function(workflow, input){ return call('runWorkflow', { workflow: String(workflow), input: input || {} }); },
    // Save a pikeblob: ref to the user's device (browser download). The
    // download anchor is clicked in the parent document — sandboxed frames
    // can't trigger save dialogs themselves.
    downloadFile: function(ref, filename){ return call('downloadFile', { ref: ref, filename: filename || null }); },
    // Trigger a browser download of raw text/CSV content without needing Azure
    // Blob storage. The anchor is clicked in the parent document to bypass the
    // sandbox's lack of allow-downloads.
    downloadContent: function(content, filename, mimeType){ return call('downloadContent', { content: String(content), filename: String(filename || 'download'), mimeType: String(mimeType || 'text/plain') }); },
    // The app's document-template bank (.docx templates for Generate Document
    // workflow steps) -> [{ id, name, ref, filename }].
    listTemplates: function(){ return call('listTemplates'); },
    // Upload a .docx into the template bank -> { id, name, ref, filename }.
    // Rejects non-docx / >15MB / missing permission — always catch. Same
    // in-memory re-wrap as uploadFile (see the comment there).
    uploadTemplate: function(file, opts){
      var send = function(f){ return call('uploadTemplate', Object.assign({ file: f }, opts || {})); };
      if (file && typeof file.arrayBuffer === 'function' && typeof File === 'function') {
        var name = file.name || (opts && opts.filename) || 'template.docx';
        return file.arrayBuffer().then(function(buf){
          return send(new File([buf], name, { type: file.type || '' }));
        }).catch(function(){ return send(file); });
      }
      return send(file);
    },
    // The app's knowledge bases -> [{ id, name, description, purpose, document_count }].
    // purpose 'templates' marks the document-template bank behind Pike.listTemplates.
    listKnowledgeBases: function(){ return call('listKnowledgeBases'); },
    // Documents in a knowledge base, by KB name (case-insensitive) or id ->
    // [{ id, name, filename, status, error, chunk_count, created_at }].
    listDocuments: function(kb){ return call('listDocuments', { kb: String(kb) }); },
    // Delete one document by the id from Pike.listDocuments. ADMIN-ONLY —
    // rejects with a permission message for non-admins, and with a "template
    // in use" message when a templates-bank doc still backs a workflow step.
    // Always catch.
    deleteDocument: function(kb, docId){ return call('deleteDocument', { kb: String(kb), docId: String(docId) }); },
    // Delete a whole knowledge base AND ALL ITS DOCUMENTS, by name or id.
    // ADMIN-ONLY and destructive — same rejections as deleteDocument; always
    // confirm with the user and catch.
    deleteKnowledgeBase: function(kb){ return call('deleteKnowledgeBase', { kb: String(kb) }); },
    // Resolved app theme colors (also synchronously available as window.__pikeTheme).
    theme: function(){ return call('theme'); },
    // Leaflet tile layer for the app's configured basemap ->
    // { url, attribution, maxZoom }. The URL is a proxy on the Pike backend, so
    // the provider key never enters this sandbox. Defaults to the current
    // theme's variant; pass 'light' or 'dark' to force one.
    basemap: function(scheme){ return call('basemap', { scheme: scheme || null }); },
    // Page navigation — open another page by its ID or (case-insensitive)
    // name. Optionally pass a small JSON object (<= 2000 chars serialized)
    // that the destination page reads synchronously via Pike.params().
    // Three keys are understood by STANDARD pages too, and travel as native
    // URL params: { record: '<id>' } hydrates a record form, and
    // { filters: [{col,op,value}], table: '<name or id>' } narrows a list.
    navigate: function(pageId, params){ return call('navigate', { pageId: String(pageId), params: params || null }); },
    // Open a record's standard page (name, linked-to chips, child tabs, edit)
    // — no destination page and no authoring needed; in the published portal
    // it opens the record panel over this page. Pike.openRecord('Work Orders', id)
    openRecord: function(table, recordId){ return call('openRecord', { table: String(table), id: String(recordId) }); },
    // Params handed to this page by Pike.navigate (empty object when none).
    params: function(){ return window.__pikeParams || {}; },
    // The counterpart to navigate: one step back through the host's own
    // history -> { ok: true }, or { ok: false } when there is nowhere to go
    // (nothing happens in that case, so this is safe to call blind). In the
    // published portal it can never step out of the app.
    back: function(){ return call('back'); },
    // Is there anywhere to go back to right now? -> true | false. Use it to
    // show or hide your own back control. A portal SHELL page gets the same
    // answer as 'canBack' on every 'pike:page' event, which is how it keeps
    // that control in sync without polling.
    canGoBack: function(){ return call('canGoBack'); },
    listPages: function(){ return call('listPages'); },
    // Make an authenticated API call to the Pike backend via the parent frame.
    // path must start with /api/v1/. Returns {ok, status, data}.
    // opts: { method, body } — body is serialised to JSON automatically.
    // Use this from sections that need backend access without a local service.
    fetch: function(path, opts){ return call('fetch', {path: String(path), opts: opts || {}}); },
    // Cross-section event bus — publish to siblings on the same page.
    // Pike.publish('filter-changed', { status: 'active' })
    publish: function(event, payload){
      parent.postMessage({ __pike: true, dir: 'publish', event: String(event), payload: payload !== undefined ? payload : null }, '*');
    },
    // Pike.subscribe('filter-changed', function(payload){ ... }) — returns an unsubscribe fn.
    // A portal SHELL page also receives 'pike:page' ({id, name}) from the host
    // every time the active page changes — that's how it highlights its nav.
    subscribe: function(event, handler){
      var key = String(event);
      if(!_subs[key]) _subs[key] = [];
      _subs[key].push(handler);
      return function(){ _subs[key] = (_subs[key] || []).filter(function(h){ return h !== handler; }); };
    }
  };

  // ── Runtime diagnostics ────────────────────────────────────────────────
  // The generator writes this page and never learns what it did. Everything
  // below ships the page's own failures back to the host, which forwards them
  // to the backend so the NEXT refine sees the stack trace instead of guessing
  // from "still not working". Nothing here can break the page: every path is
  // wrapped, and console output is always passed through to the real console.
  var _diagSeen = {}, _diagCount = 0;
  function _diag(level, message, source){
    try {
      if(_diagCount >= 200) return;          // runaway render loop — stop reporting
      var msg = String(message == null ? '' : message).slice(0, 2000);
      if(!msg) return;
      var key = level + '|' + msg;
      if(_diagSeen[key]) return;             // one report per distinct failure
      _diagSeen[key] = 1; _diagCount++;
      parent.postMessage({ __pike: true, dir: 'diag',
        entry: { level: level, message: msg, source: String(source || '').slice(0, 300) } }, '*');
    } catch(_e){}
  }
  window.addEventListener('error', function(e){
    // A SyntaxError in this page's own <script> surfaces here with no stack.
    var where = e && e.filename ? (e.filename + ':' + (e.lineno || 0)) : '';
    _diag('error', (e && (e.message || (e.error && e.error.message))) || 'Uncaught error', where);
  });
  window.addEventListener('unhandledrejection', function(e){
    var r = e && e.reason;
    _diag('error', 'Unhandled promise rejection: ' + ((r && (r.message || r)) || 'unknown'),
          (r && r.stack ? String(r.stack).split('\\n')[1] : '') || '');
  });
  ['error','warn'].forEach(function(level){
    var original = console[level] ? console[level].bind(console) : function(){};
    console[level] = function(){
      try {
        var parts = [];
        for(var i = 0; i < arguments.length; i++){
          var a = arguments[i];
          parts.push(typeof a === 'string' ? a
            : (a instanceof Error ? (a.message + (a.stack ? ' | ' + String(a.stack).split('\\n')[1] : ''))
            : (function(){ try { return JSON.stringify(a); } catch(_e){ return String(a); } })()));
        }
        _diag(level, parts.join(' '), '');
      } catch(_e){}
      original.apply(null, arguments);      // never swallow the developer's own output
    };
  });

  // Report our content height to a host that sizes its card to the page.
  //
  // Opt-in, because it is only meaningful when the host ALSO drops the reset's
  // viewport-high body (see buildSrcDoc). Inside a fixed box the body is as
  // tall as the box by design, so every page would report back the height it
  // was already given — a fixed point at whatever it booted with, and dead
  // space below short content that never resolves.
  if (window.__pikeAutoHeight === true) {
    var _lastH = 0, _hFrame = 0;
    var _measure = function(){
      _hFrame = 0;
      // NOT documentElement.scrollHeight: the root element's scrolling area is
      // spec'd to include the viewport, so it never reports less than the
      // frame's own height — a short page in a tall box measures the box and
      // the frame can never shrink. Its BORDER BOX has no such floor (once
      // min-height:0 is in, see buildSrcDoc), and body.scrollHeight catches
      // anything overflowing the root, e.g. an absolutely positioned overlay.
      var de = document.documentElement, b = document.body;
      var h = Math.ceil(Math.max(
        de ? de.getBoundingClientRect().height : 0,
        b ? b.getBoundingClientRect().height : 0,
        b ? b.scrollHeight : 0));
      if(!h || Math.abs(h - _lastH) < 2) return;   // ignore sub-pixel churn
      _lastH = h;
      try { parent.postMessage({ __pike: true, dir: 'height', px: h }, '*'); } catch(_e){}
    };
    // Coalesce to one measurement per painted frame: a page that renders a
    // list row by row would otherwise post once per row.
    var _schedule = function(){ if(!_hFrame) _hFrame = requestAnimationFrame(_measure); };
    try {
      var _ro = new ResizeObserver(_schedule);
      _ro.observe(document.documentElement);
      if(document.body) _ro.observe(document.body);
    } catch(_e){}
    // Late height changes a resize of the root may not cover on its own:
    // webfonts swapping in, images arriving, async data finishing.
    window.addEventListener('load', _schedule);
    _schedule();
  }

  // Ask the parent to push the current theme once the page is ready.
  parent.postMessage({ __pike: true, dir: 'ready' }, '*');
})();`

/** Stable URLs served by the `pike-leaflet-sandbox-assets` plugin (vite.config).
 *  Unhashed on purpose — the null-origin frame builds them from `origin`. */
const LEAFLET_JS = '/vendor/leaflet/leaflet.js'
const LEAFLET_CSS = '/vendor/leaflet/leaflet.css'

/** Does this page actually want a map? ~150 KB of Leaflet is not worth paying on
 *  every generated page, so the tags go in only when the code reaches for it.
 *  Matches what the MAPS section of the generator prompt tells the model to
 *  emit: an element with `pk-map`, and `L.map(...)` to drive it. */
function needsLeaflet(content: CustomPageContent | null): boolean {
  if (!content) return false
  const src = `${content.html ?? ''}${content.js ?? ''}${content.css ?? ''}`
  return src.includes('pk-map') || /\bL\.map\s*\(/.test(src)
}

/** Served by the same plugin, from node_modules/chart.js. */
const CHARTJS_JS = '/vendor/chartjs/chart.umd.js'

/** Chart.js only when the page draws a chart — same reasoning as Leaflet.
 *  Imported HTML apps (see the backend's html_app_import) mostly arrive with a
 *  CDN copy, which the import drops in favour of this one. */
function needsChartJs(content: CustomPageContent | null): boolean {
  if (!content) return false
  return /\bnew\s+Chart\s*\(/.test(content.js ?? '') || /\bnew\s+Chart\s*\(/.test(content.html ?? '')
}

function buildSrcDoc(content: CustomPageContent | null, tokens: Record<string, string>, paramsJson?: string | null, autoHeight = false): string {
  const html = content?.html ?? ''
  const css = content?.css ?? ''
  const js = content?.js ?? ''
  // Absolute, for the same reason the font faces are (see themeCss): the frame
  // is null-origin, so a relative path has nothing sensible to resolve against.
  const origin = typeof window !== 'undefined' ? window.location.origin : ''
  // Classic `<script src>` and `<link rel=stylesheet>` are NOT CORS-gated, which
  // is what makes this work at all from an opaque origin — a module import or a
  // fetch() of the same file would be blocked.
  const leaflet = needsLeaflet(content)
    ? `<link rel="stylesheet" href="${origin}${LEAFLET_CSS}" />\n<script src="${origin}${LEAFLET_JS}"></script>`
    : ''
  const chartjs = needsChartJs(content) ? `<script src="${origin}${CHARTJS_JS}"></script>` : ''
  // Escape "<" as the JS escape sequence backslash-u003c: the ?pp= query
  // string is attacker-craftable via a shared link, and an unescaped "</script>" inside
  // a param value would break out of the tag and inject script into a frame
  // that has Pike bridge access.
  const safeParams = (paramsJson ?? 'null').replace(/</g, '\\u003c')
  // The reset gives body `min-height:100vh` so a short page still paints a
  // full-bleed background in a fixed box. When the host sizes ITSELF to us that
  // rule inverts the relationship: the body fills the box, the root's height
  // stops meaning "how tall is the content", and the frame can never shrink.
  // Emitted after the theme so it beats the reset, and before the author's CSS
  // so a page that genuinely wants a tall body still wins.
  const autoHeightCss = autoHeight ? '<style>html,body{min-height:0;}</style>' : ''
  return `<!doctype html>
<html>
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<style id="pike-theme">${themeCss(tokens)}</style>
${autoHeightCss}
${leaflet}
${chartjs}
<style>${css}</style>
</head>
<body>
${html}
<script>window.__pikeTheme = ${JSON.stringify(themeColors(tokens))};</script>
<script>window.__pikeAutoHeight = ${autoHeight ? 'true' : 'false'};</script>
<script>window.__pikeParams = ${safeParams};</script>
<script>${PIKE_SHIM}</script>
<script>${js}</script>
</body>
</html>`
}

/** Is there an earlier entry in THIS single-page session to step back to?
 *
 *  React Router stamps a monotonically increasing `idx` into `history.state`,
 *  so `idx > 0` means the entry before this one is one the app itself pushed.
 *  At `idx === 0` — the tab opened straight onto this URL — `history.back()`
 *  would leave the app entirely, which is never what a page's own back control
 *  should do, so we refuse instead. A host with a stricter rule (the published
 *  portal, which must not step out of `/published/`) passes its own answer.
 */
function hostCanGoBack(): boolean {
  if (typeof window === 'undefined') return false
  const idx = (window.history.state as { idx?: number } | null)?.idx
  return typeof idx === 'number' && idx > 0
}

interface CustomPageFrameProps {
  content: CustomPageContent | null
  orgId: string
  appId: string
  className?: string
  title?: string
  refreshKey?: number
  /** Shared key for cross-section messaging. All frames with the same key on a
   *  page form a broker group; Pike.publish() from one fan-outs to the rest. */
  brokerKey?: string
  /** Navigation params for this page (from ?pp=) — exposed to the page's JS as Pike.params(). */
  params?: Record<string, unknown> | null
  /** Section or dashboard id this content belongs to. When set, runtime errors
   *  the page reports are forwarded to the backend and shown to the generator
   *  on the next refine. Omit for previews, where the author is already
   *  watching the console and there is no saved target to attribute them to. */
  targetId?: string
  /** Override Pike.navigate() destination — used by PublishedPortal to stay in /published/. */
  onNavigatePage?: (pageId: string, params?: Record<string, unknown> | null) => void
  /** Override Pike.listPages() — used by PublishedPortal so a published page sees
   *  the SNAPSHOT's nav pages rather than the author's live drafts (which a
   *  portal-only member cannot read anyway). */
  onListPages?: () => Array<{ id: string; name: string }>
  /** Override Pike.back() — the published portal supplies one that closes an
   *  open tool panel first and never steps outside the portal. Without it,
   *  back is a plain router step guarded by `hostCanGoBack`. */
  onBack?: () => void
  /** Whether Pike.back() has anywhere to go. Defaults to the host history
   *  depth; a host with a narrower notion of "inside the app" passes its own. */
  canGoBack?: boolean
  /** The page called `Pike.subscribe`-ready. Fires after the frame registers in
   *  its broker group, so a `pikeEmit` from here reaches it. */
  onReady?: () => void
  /** Size the frame to the page's own content instead of filling the box the
   *  host gives it. An iframe has no intrinsic height, so without this a host
   *  that wants "as tall as it needs to be" has to guess a number — and a
   *  short page then sits in a tall card with dead space under it.
   *
   *  The caller must leave the wrapper free to take the height: pass a
   *  `className` with no `h-full`/`flex-1`, and bound it with min-h/max-h on
   *  the parent rather than a fixed height. */
  autoHeight?: boolean
}

/** Bounds applied to a reported content height.
 *
 *  The ceiling is the important one: past it the frame stops growing and the
 *  page scrolls INSIDE the iframe, exactly as it does today in a fixed box. A
 *  host clipping an over-tall frame with `overflow-hidden` would instead make
 *  the overflow unreachable, so the clamp has to live here rather than only in
 *  the host's CSS. Keep any `max-h-*` a host puts on the wrapper in step with
 *  this number.
 *
 *  The floor only stops a page that reports a sliver from collapsing to an
 *  invisible line. It used to be 120px, so a one-line status banner or a row
 *  holding a single button sat in a tall empty box. Before the first report
 *  the host's own placeholder height applies (see the wrapper below); a page
 *  that never reports keeps that. */
const AUTO_HEIGHT_MIN = 24
const AUTO_HEIGHT_MAX = 760

export function CustomPageFrame({ content, orgId, appId, className, title, refreshKey, brokerKey, params, targetId, onNavigatePage, onListPages, onBack, canGoBack, onReady, autoHeight }: CustomPageFrameProps) {
  // Mounted iframe elements by frame key — both double-buffer slots. Message
  // routing, theme pushes and broker registration all go through this map.
  const frameEls = useRef(new Map<string, HTMLIFrameElement>())
  const user = useAuthStore((s) => s.user)
  const navigate = useNavigate()
  const tableMapRef = useRef<Map<string, string> | null>(null)
  // KB name/id -> id, app-scoped (a foreign UUID must appear in the app's own
  // list to resolve). Cleared after deleteKnowledgeBase so stale names die.
  const kbMapRef = useRef<Map<string, string> | null>(null)
  // Pike.resolveUsers cache: app-member display info plus negative entries for
  // ids that failed to resolve (a dead id costs one request per frame, not one
  // per call).
  const userMapRef = useRef<Map<string, PikeUserInfo | null> | null>(null)
  // Pike.previewFile target — rendered as a FilePreviewModal in THIS (parent)
  // document, because sandboxed frames can't run the browser's PDF viewer.
  const [preview, setPreview] = useState<{ src: string; name?: string } | null>(null)
  // Pike.openRecord — the drill-down that needs no destination page at all, so
  // a generated page can open a row the same way a kanban card does.
  const [drillRecord, setDrillRecord] = useState<{ tableId: string; recordId: string } | null>(null)
  const [drillOpen, setDrillOpen] = useState(false)

  // Serialized navigation params baked into the doc (null when none) — theme
  // changes flow over postMessage without a rebuild, so params survive them.
  const paramsJson = useMemo(() => (params ? JSON.stringify(params) : null), [params])

  // Last content height the page reported (autoHeight only). Deliberately NOT
  // cleared when the content changes: holding the outgoing page's height until
  // the incoming one reports its own keeps the card from collapsing to its
  // min-height and snapping back during a swap.
  const [contentHeight, setContentHeight] = useState<number | null>(null)

  // Bake the CURRENT theme into the doc on every (re)build. Theme *changes*
  // while mounted are pushed via postMessage below (no reload), so srcDoc only
  // rebuilds when the page content or navigation params change.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const srcDoc = useMemo(() => buildSrcDoc(content, readThemeTokens(), paramsJson, autoHeight), [content, paramsJson, autoHeight])

  // Browsers don't reliably reload an already-mounted iframe when only its
  // `srcdoc` attribute changes — so on soft navigation the frame can mount with
  // empty content (before the async section/page fetch resolves) and then never
  // re-render the new doc, leaving a blank preview until a hard refresh. Keying
  // each frame on a content signature forces a fresh iframe whenever the
  // content changes (incl. null → loaded), which guarantees the new srcDoc is
  // rendered — the double buffer below decides when the fresh frame is SHOWN.
  const contentKey = useMemo(() => {
    const c = content
    let base = c ? `${(c.html ?? '').length}:${(c.css ?? '').length}:${(c.js ?? '').length}` : 'empty'
    // Navigating to the SAME page with different params must remount the
    // iframe (the srcDoc alone doesn't reload reliably — see above). Appended
    // only when params exist so existing keys stay byte-identical.
    if (paramsJson) base = `${base}@${paramsJson}`
    return refreshKey ? `${base}#${refreshKey}` : base
  }, [content, paramsJson, refreshKey])

  // Double buffer: the first frame mounts visible immediately (nothing behind
  // it to preserve); every later contentKey change mounts a hidden 'pending'
  // frame instead of remounting in place, and the swap waits for the new
  // page's ready signal — so the outgoing page stays painted for the whole
  // boot gap instead of flashing blank.
  const [frames, setFrames] = useState<FrameDesc[]>(() => [{ key: contentKey, doc: srcDoc, status: 'live' }])

  // Reconcile the buffers with the current content DURING render (the
  // adjust-state-on-prop-change pattern — React re-renders with the new frames
  // before committing, so the pending buffer mounts in the same pass).
  const frameIdx = frames.findIndex((f) => f.key === contentKey)
  if (frameIdx === -1) {
    // New content: keep only the newest live frame (a retiring frame
    // mid-overlap goes now) and REPLACE any pending frame (builder preview
    // typing) — so there are never more than two iframes.
    const live = frames.filter((f) => f.status === 'live')
    const keep = live.length ? [live[live.length - 1]] : []
    setFrames([...keep, { key: contentKey, doc: srcDoc, status: 'pending' }])
  } else if (frameIdx !== frames.length - 1 || frames[frameIdx].doc !== srcDoc) {
    // Content flipped back to (or length-collided with) a frame we still have:
    // drop anything newer (a pending frame for an abandoned key) and refresh
    // the doc in place — parity with the old single-iframe behavior for
    // contentKey collisions.
    const kept = frames.slice(0, frameIdx + 1)
    if (kept[frameIdx].doc !== srcDoc) kept[frameIdx] = { ...kept[frameIdx], doc: srcDoc }
    setFrames(kept)
  }

  // Swap a loaded pending frame in. Idempotent — ready, onLoad and the wedge
  // timer below can all fire for the same frame.
  const promote = useCallback((key: string) => {
    setFrames((prev) => {
      const target = prev.find((f) => f.key === key)
      if (!target || target.status === 'live') return prev
      return prev.map((f) => (f.key === key ? { ...f, status: 'live' as const } : f))
    })
    // Retire everything older only after the browser has painted with the new
    // frame on top (double rAF), so the swap never shows a blank in between.
    // Frames are chronological, so slicing at the promoted key can never drop
    // a newer frame, and a stale callback for a removed key is a no-op.
    requestAnimationFrame(() => requestAnimationFrame(() => {
      setFrames((prev) => {
        const i = prev.findIndex((f) => f.key === key)
        return i <= 0 ? prev : prev.slice(i)
      })
    }))
  }, [])

  // Which buffer is actually on screen. Read by the height reporter: a pending
  // frame booting behind the current page must not resize the card to its
  // half-rendered height before it is shown.
  const liveKeyRef = useRef<string | null>(null)
  useEffect(() => {
    const live = frames.filter((f) => f.status === 'live')
    liveKeyRef.current = live.length ? live[live.length - 1].key : null
  }, [frames])

  // Wedge fallback: a page whose inline script blocks parsing fires neither
  // ready nor load — force the swap rather than hiding the new page forever.
  // Replacing the pending frame resets the timer via the deps.
  useEffect(() => {
    const pending = frames.find((f) => f.status === 'pending')
    if (!pending) return
    const t = setTimeout(() => promote(pending.key), 4000)
    return () => clearTimeout(t)
  }, [frames, promote])

  const pushTheme = useCallback(() => {
    const tokens = readThemeTokens()
    const msg = { __pike_theme: true, css: themeCss(tokens), colors: themeColors(tokens) }
    // Both buffers: a theme switch mid-swap must restyle the still-visible
    // outgoing frame as well as the loading one.
    for (const el of frameEls.current.values()) el.contentWindow?.postMessage(msg, '*')
  }, [])

  // Re-push theme to the live frame when the app theme changes (next-themes
  // toggles the class/style on <html>).
  useEffect(() => {
    const obs = new MutationObserver(() => pushTheme())
    obs.observe(document.documentElement, { attributes: true, attributeFilter: ['class', 'style'] })
    return () => obs.disconnect()
  }, [pushTheme])

  const loadTableMap = useCallback(async (force = false): Promise<Map<string, string>> => {
    if (tableMapRef.current && !force) return tableMapRef.current
    const tables = await tablesApi.list(orgId, appId)
    const map = new Map<string, string>()
    for (const t of tables) {
      const id = (t as { id: string }).id
      const display = (t as { display_name?: string | null }).display_name
      const name = (t as { name?: string }).name
      if (display) map.set(display.toLowerCase(), id)
      if (name) map.set(name.toLowerCase(), id)
    }
    tableMapRef.current = map
    return map
  }, [orgId, appId])

  const loadUserMap = useCallback(async (): Promise<Map<string, PikeUserInfo | null>> => {
    if (userMapRef.current) return userMapRef.current
    try {
      const members = await membersApi.list(orgId, appId)
      const map = new Map<string, PikeUserInfo | null>()
      for (const m of members) {
        map.set(m.user_id, { id: m.user_id, name: m.user_full_name || null, email: m.user_email || null })
      }
      userMapRef.current = map
      return map
    } catch {
      // Offline / failed fetch: resolve via the per-id fallback only and do
      // NOT cache, so the next call retries the members list.
      return new Map<string, PikeUserInfo | null>()
    }
  }, [orgId, appId])

  const resolveTableId = useCallback(async (tableName: string): Promise<string> => {
    const key = String(tableName || '').toLowerCase()
    let map = await loadTableMap()
    if (!map.has(key)) map = await loadTableMap(true)
    const id = map.get(key)
    if (!id) throw new Error(`Unknown table: "${tableName}"`)
    return id
  }, [loadTableMap])

  const loadKbMap = useCallback(async (force = false): Promise<Map<string, string>> => {
    if (kbMapRef.current && !force) return kbMapRef.current
    let kbs
    try {
      kbs = await knowledgeBasesApi.list(appId)
    } catch (err) {
      throw bridgeError(err, 'Pike: could not look up knowledge bases')
    }
    const map = new Map<string, string>()
    for (const k of kbs) {
      map.set(k.id, k.id)
      if (k.name) map.set(k.name.toLowerCase(), k.id)
    }
    kbMapRef.current = map
    return map
  }, [appId])

  const resolveKbId = useCallback(async (kb: string): Promise<string> => {
    if (!kb) throw new Error('Pike: knowledge base name or id is required')
    const key = UUID_RE.test(kb) ? kb : kb.toLowerCase()
    let map = await loadKbMap()
    if (!map.has(key)) map = await loadKbMap(true) // retry: KB created after first load
    const id = map.get(key)
    if (!id) throw new Error(`Unknown knowledge base: "${kb}"`)
    return id
  }, [loadKbMap])

  const handleCall = useCallback(async (method: string, params: Record<string, unknown>): Promise<unknown> => {
    switch (method) {
      case 'listTables': {
        const tables = await tablesApi.list(orgId, appId)
        return tables.map((t) => ({
          id: (t as { id: string }).id,
          name: (t as { display_name?: string | null }).display_name
            ?? (t as { name?: string }).name
            ?? '',
        }))
      }
      case 'query': {
        const tableId = await resolveTableId(String(params.table ?? ''))
        const pageSize = Number(params.limit ?? 50) || 50
        const offset = Math.max(Number(params.offset ?? 0) || 0, 0)
        const res = await tablesApi.listRecords(orgId, tableId, {
          page: Math.floor(offset / pageSize) + 1,
          page_size: pageSize,
          sort_col: params.sort_col as string | undefined,
          sort_dir: params.sort_dir as 'asc' | 'desc' | undefined,
          search: params.search as string | undefined,
          filter_col: params.filter_col as string | undefined,
          filter_val: params.filter_val as string | undefined,
        })
        return { items: res.items, total: res.total }
      }
      case 'createRecord': {
        const tableId = await resolveTableId(String(params.table ?? ''))
        const data = (params.data ?? {}) as Record<string, unknown>
        try {
          return await tablesApi.createRecord(orgId, tableId, data)
        } catch (err) {
          if (!isOfflineError(err) || !offlineWritesAllowed()) throw err
          // Offline: queue for replay. The page gets an optimistic ack — note
          // there's no real server id yet (documented limitation).
          const queued = await enqueueWrite({ method: 'createRecord', orgId, tableId, data })
          return { ok: true, queued: true, id: queued.id }
        }
      }
      case 'updateRecord': {
        const tableId = await resolveTableId(String(params.table ?? ''))
        const recordId = String(params.id ?? '')
        const data = (params.data ?? {}) as Record<string, unknown>
        try {
          return await tablesApi.updateRecord(orgId, tableId, recordId, data)
        } catch (err) {
          if (!isOfflineError(err) || !offlineWritesAllowed()) throw err
          await enqueueWrite({ method: 'updateRecord', orgId, tableId, recordId, data })
          return { ok: true, queued: true }
        }
      }
      case 'deleteRecord': {
        const tableId = await resolveTableId(String(params.table ?? ''))
        const recordId = String(params.id ?? '')
        try {
          await tablesApi.deleteRecord(orgId, tableId, recordId)
          return { ok: true }
        } catch (err) {
          if (!isOfflineError(err) || !offlineWritesAllowed()) throw err
          await enqueueWrite({ method: 'deleteRecord', orgId, tableId, recordId })
          return { ok: true, queued: true }
        }
      }
      case 'currentUser': {
        if (!user) return null
        return { id: user.id, name: user.full_name ?? null, email: user.email ?? null }
      }
      case 'resolveUsers': {
        const rawIds = params.ids
        if (!Array.isArray(rawIds)) throw new Error('Pike.resolveUsers: expected an array of user ids')
        // Dedupe + cap (mirrors the query page-size cap) so a page can pass
        // items.map(r => r.updated_by) without pre-filtering.
        const ids = [...new Set(rawIds.map((v) => String(v ?? '').trim()).filter(Boolean))].slice(0, 200)
        const map = await loadUserMap()
        const out: Record<string, PikeUserInfo | null> = {}
        const misses: string[] = []
        for (const id of ids) {
          if (map.has(id)) out[id] = map.get(id) ?? null
          else if (UUID_RE.test(id)) misses.push(id)
          else {
            out[id] = null
            map.set(id, null)
          }
        }
        // Actors without an AppMembership row (org admins, removed members)
        // still resolve via the org profile endpoint.
        await Promise.all(misses.map(async (id) => {
          try {
            const u = await usersApi.getOrgMember(orgId, id)
            const info: PikeUserInfo = { id: u.id, name: u.full_name || null, email: u.email || null }
            out[id] = info
            map.set(id, info)
          } catch {
            out[id] = null
            map.set(id, null)
          }
        }))
        return out
      }
      case 'resolveFileUrl': {
        const parsed = parseBlobRef(String(params.ref ?? ''))
        if (!parsed) return { url: String(params.ref ?? '') } // non-blob value passes through
        const r = await filesApi.getUrl(appId, parsed.id)
        return { url: r.url, filename: r.filename, content_type: r.content_type }
      }
      case 'previewFile': {
        const raw = String(params.ref ?? '')
        const parsed = parseBlobRef(raw)
        if (!parsed) throw new Error('Pike.previewFile: expected a pikeblob: reference')
        // Bare refs (e.g. written by workflows via make_blob_ref) carry no
        // filename/content-type, which the modal needs to pick its renderer
        // (PDF iframe vs image) — enrich from the permission-checked URL
        // endpoint before opening.
        let src = raw
        let name = parsed.filename
        if (!parsed.filename || !parsed.contentType) {
          const r = await filesApi.getUrl(appId, parsed.id)
          src = buildBlobRef({ id: parsed.id, filename: r.filename, contentType: r.content_type })
          name = r.filename ?? name
        }
        setPreview({ src, name })
        return { ok: true }
      }
      case 'uploadFile': {
        // A File survives postMessage structured cloning, so the page hands us
        // the real object. No offline outbox here: a replayed upload can't mint
        // the ref the page needs immediately, so offline uploads just reject.
        const file = params.file
        if (!(file instanceof Blob)) throw new Error('Pike.uploadFile: expected a File or Blob')
        if (!appId) throw new Error('Pike.uploadFile: no app context')
        if (file.size === 0) throw new Error('Pike.uploadFile: file is empty')
        // Mirror of backend MAX_ATTACHMENT_BYTES — fail fast client-side.
        if (file.size > 50 * 1024 * 1024) throw new Error('Pike.uploadFile: file too large (max 50 MB)')
        const name = (file instanceof File && file.name) || String(params.filename ?? 'file')
        const toSend = file.type ? file : new File([file], name, { type: guessMimeFromExt(name) })
        const resp = await filesApi.upload(appId, toSend, { filename: name })
        return {
          id: resp.id,
          ref: buildBlobRef({ id: resp.id, filename: resp.filename, contentType: resp.content_type }),
          url: resp.url,
          name: resp.filename,
          contentType: resp.content_type,
          size: resp.size,
        }
      }
      case 'deleteFile': {
        const parsed = parseBlobRef(String(params.ref ?? ''))
        if (!parsed) throw new Error('Pike.deleteFile: expected a pikeblob: reference')
        await filesApi.remove(appId, parsed.id)
        return { ok: true }
      }
      case 'listTemplates': {
        if (!appId) throw new Error('Pike.listTemplates: no app context')
        try {
          const rows = await documentTemplatesApi.list(appId)
          return rows.map((t) => ({ id: t.id, name: t.title, ref: t.ref, filename: t.filename }))
        } catch (err) {
          throw bridgeError(err, 'Pike.listTemplates failed')
        }
      }
      case 'uploadTemplate': {
        const file = params.file
        if (!(file instanceof Blob)) throw new Error('Pike.uploadTemplate: expected a File or Blob')
        if (!appId) throw new Error('Pike.uploadTemplate: no app context')
        if (file.size === 0) throw new Error('Pike.uploadTemplate: file is empty')
        // Mirror of backend MAX_TEMPLATE_BYTES — fail fast client-side.
        if (file.size > 15 * 1024 * 1024) throw new Error('Pike.uploadTemplate: file too large (max 15 MB)')
        const name = (file instanceof File && file.name) || String(params.filename ?? 'template.docx')
        // Uniform re-wrap: FormData needs a named File, and a missing type is
        // inferred from the extension (docx is in EXT_MIME).
        const toSend = new File([file], name, { type: file.type || guessMimeFromExt(name) })
        try {
          const t = await documentTemplatesApi.upload(appId, toSend)
          return { id: t.id, name: t.title, ref: t.ref, filename: t.filename }
        } catch (err) {
          throw bridgeError(err, 'Pike.uploadTemplate failed')
        }
      }
      case 'listKnowledgeBases': {
        if (!appId) throw new Error('Pike.listKnowledgeBases: no app context')
        try {
          const kbs = await knowledgeBasesApi.list(appId)
          return kbs.map((k) => ({
            id: k.id,
            name: k.name,
            description: k.description ?? null,
            purpose: k.purpose ?? null,
            document_count: k.document_count,
          }))
        } catch (err) {
          throw bridgeError(err, 'Pike.listKnowledgeBases failed')
        }
      }
      case 'listDocuments': {
        const kbId = await resolveKbId(String(params.kb ?? '').trim())
        try {
          const docs = await knowledgeBasesApi.listDocuments(appId, kbId)
          return docs.map((d) => ({
            id: d.id,
            name: d.title,
            filename: d.source_filename ?? null,
            status: d.status,
            error: d.error ?? null,
            chunk_count: d.chunk_count,
            created_at: d.created_at,
          }))
        } catch (err) {
          throw bridgeError(err, 'Pike.listDocuments failed')
        }
      }
      case 'deleteDocument': {
        // Ids only — titles aren't unique and this is destructive. No offline
        // outbox (admin-facing; a replayed delete could hit the 409 template-
        // in-use guard) — offline just rejects. 403/409 surface via bridgeError.
        const docId = String(params.docId ?? '').trim()
        if (!UUID_RE.test(docId)) {
          throw new Error('Pike.deleteDocument: docId must be a document id from Pike.listDocuments')
        }
        const kbId = await resolveKbId(String(params.kb ?? '').trim())
        try {
          await knowledgeBasesApi.deleteDocument(appId, kbId, docId)
          return { ok: true }
        } catch (err) {
          throw bridgeError(err, 'Pike.deleteDocument failed')
        }
      }
      case 'deleteKnowledgeBase': {
        const kbId = await resolveKbId(String(params.kb ?? '').trim())
        try {
          await knowledgeBasesApi.remove(appId, kbId)
          kbMapRef.current = null // the cached name->id entry is now dead
          return { ok: true }
        } catch (err) {
          throw bridgeError(err, 'Pike.deleteKnowledgeBase failed')
        }
      }
      case 'runWorkflow': {
        const target = String(params.workflow ?? '').trim()
        if (!target) throw new Error('Pike.runWorkflow: workflow id or name is required')
        const rawInput = params.input
        if (rawInput !== null && rawInput !== undefined && (typeof rawInput !== 'object' || Array.isArray(rawInput))) {
          throw new Error('Pike.runWorkflow: input must be a plain object')
        }
        const input = (rawInput ?? {}) as Record<string, unknown>
        // Resolve id-or-name against THIS app's workflows (mirrors `navigate`)
        // so a foreign id leaked into page JS can't be run from here. The list
        // endpoint is builder/config-gated, so portal-only roles may 403 on it
        // — for a UUID target fall back to running directly (the run endpoint
        // still enforces the per-workflow Run permission server-side).
        let workflows: Awaited<ReturnType<typeof workflowsApi.list>> | null = null
        try {
          workflows = await workflowsApi.list(orgId, appId)
        } catch (err) {
          if ((err as { response?: { status?: number } })?.response?.status !== 403) {
            throw bridgeError(err, 'Pike.runWorkflow: could not look up workflows')
          }
        }
        let workflowId: string
        if (workflows) {
          const want = target.toLowerCase()
          const hit = UUID_RE.test(target)
            ? workflows.find((w) => w.id === target)
            : workflows.find((w) => (w.name ?? '').toLowerCase() === want)
          if (!hit) throw new Error(`Pike.runWorkflow: unknown workflow "${target}"`)
          workflowId = hit.id
        } else if (UUID_RE.test(target)) {
          workflowId = target
        } else {
          throw new Error(
            `Pike.runWorkflow: your role cannot resolve workflows by name — pass the workflow id instead of "${target}"`,
          )
        }
        try {
          const r = await workflowsApi.run(orgId, appId, workflowId, input)
          return { status: r.status, run_id: r.run_id ?? null, outputs: r.outputs ?? {}, error: r.error ?? null }
        } catch (err) {
          throw bridgeError(err, 'Pike.runWorkflow failed')
        }
      }
      case 'downloadContent': {
        const content = String(params.content ?? '')
        const filename = String(params.filename || 'download')
        const mimeType = String(params.mimeType || 'text/plain')
        const blob = new Blob([content], { type: mimeType })
        const url = URL.createObjectURL(blob)
        const a = document.createElement('a')
        a.href = url
        a.download = filename
        a.click()
        setTimeout(() => URL.revokeObjectURL(url), 10_000)
        return { ok: true, filename }
      }
      case 'downloadFile': {
        const raw = String(params.ref ?? '')
        const parsed = parseBlobRef(raw)
        if (!parsed) throw new Error('Pike.downloadFile: expected a pikeblob: reference')
        let blob: Blob
        try {
          blob = await filesApi.getContent(appId, parsed.id)
        } catch (err) {
          // Offline fallback: serve prewarm-cached bytes. Real server errors
          // (403/404) must NOT fall back — surface them instead.
          if (!isOfflineError(err)) throw bridgeError(err, 'Pike.downloadFile failed')
          const cached = await getCachedAttachment(appId, parsed.id)
          if (!cached) throw new Error('Pike.downloadFile: file is not available offline')
          blob = cached
        }
        let filename = (typeof params.filename === 'string' && params.filename) || parsed.filename || ''
        if (!filename) {
          try {
            const info = await filesApi.getUrl(appId, parsed.id)
            filename = info.filename || ''
          } catch { /* keep the generic fallback below */ }
        }
        // Synthetic anchor click in THIS (parent) document — the null-origin
        // sandbox (no allow-downloads) blocks <a download> inside the frame.
        const url = URL.createObjectURL(blob)
        const a = document.createElement('a')
        a.href = url
        a.download = filename || 'download'
        a.click()
        setTimeout(() => URL.revokeObjectURL(url), 10_000)
        return { ok: true, filename: filename || 'download' }
      }
      case 'theme':
        return themeColors(readThemeTokens())
      case 'basemap': {
        // The app's tile provider, resolved to a proxy URL. The key stays
        // server-side, and the URL is absolute because this frame is
        // null-origin — a relative /api/v1/... would resolve to nothing.
        const cfg = await mapTilesApi.config(appId)
        const scheme = String(params.scheme ?? '') || schemeOf(readThemeTokens())
        const apiBase = (import.meta.env.VITE_API_BASE_URL ?? '/api/v1') as string
        const apiOrigin = apiBase.startsWith('http') ? new URL(apiBase).origin : window.location.origin
        return {
          url: apiOrigin + (scheme === 'dark' ? cfg.dark_url : cfg.light_url),
          attribution: cfg.attribution,
          maxZoom: cfg.max_zoom,
        }
      }
      case 'listPages': {
        // The portal serves this from its published snapshot — fully client
        // side, so it works offline and never needs designer-scoped access.
        if (onListPages) return onListPages()
        const pages = await dashboardsApi.list(orgId, appId)
        return pages.map((p: { id: string; name?: string | null; title?: string | null }) => ({
          id: p.id,
          name: p.name ?? p.title ?? '',
        }))
      }
      case 'navigate': {
        const target = String(params.pageId ?? params.page_id ?? '')
        if (!target) throw new Error('Pike.navigate: pageId is required')
        // Validate navigation params before touching the router: they must be
        // a plain JSON object small enough to live in the URL.
        const rawParams = params.params
        let navParams: Record<string, unknown> | null = null
        if (rawParams !== null && rawParams !== undefined) {
          if (typeof rawParams !== 'object' || Array.isArray(rawParams)) {
            throw new Error('Pike.navigate: params must be a plain object')
          }
          // Only the part that actually rides in `pp` counts against the cap —
          // a record id or a filter set leaves as its own URL param.
          if (ppPayloadSize(rawParams as Record<string, unknown>) > PIKE_PARAMS_MAX_CHARS) {
            throw new Error(`Pike.navigate: params too large (max ${PIKE_PARAMS_MAX_CHARS} chars serialized)`)
          }
          navParams = rawParams as Record<string, unknown>
        }
        if (onNavigatePage) {
          onNavigatePage(target, navParams)
          return { ok: true }
        }
        let pageId = target
        if (UUID_RE.test(target)) {
          // Validate the id belongs to THIS app — a stale id (e.g. leaked into
          // AI-generated js by an old export/import bug) must not silently
          // open another app's page.
          const pages = await dashboardsApi.list(orgId, appId)
          if (!pages.some((p: { id: string }) => p.id === target)) {
            throw new Error(`Pike.navigate: unknown page "${target}"`)
          }
        } else {
          // Resolve a page NAME (case-insensitive) — mirrors resolveTableId.
          const pages = await dashboardsApi.list(orgId, appId)
          const want = target.toLowerCase()
          const hit = pages.find((p: { id: string; name?: string | null; title?: string | null }) =>
            ((p.name ?? p.title ?? '') as string).toLowerCase() === want)
          if (!hit) throw new Error(`Pike.navigate: unknown page "${target}"`)
          pageId = hit.id
        }
        // A `table` param may name a table rather than identify it; the filter
        // set it tags is read by widgets that match on the id.
        let filterTableId: string | null = null
        if (navParams && typeof navParams.table === 'string' && navParams.filters) {
          try { filterTableId = await resolveTableId(navParams.table) } catch { filterTableId = navParams.table }
        }
        navigate(`/orgs/${orgId}/apps/${appId}/pages/${pageId}/view${encodeNavQuery(navParams, filterTableId)}`)
        return { ok: true }
      }
      case 'canGoBack':
        return canGoBack ?? hostCanGoBack()
      case 'back': {
        // Refuse rather than throw: a page that renders a back control from
        // `canGoBack()` shouldn't have to handle a race where the answer went
        // stale between the check and the click.
        if (!(canGoBack ?? hostCanGoBack())) return { ok: false }
        if (onBack) onBack()
        else navigate(-1)
        return { ok: true }
      }
      case 'openRecord': {
        const recordId = String(params.id ?? '')
        if (!recordId) throw new Error('Pike.openRecord: recordId is required')
        const tableId = await resolveTableId(String(params.table ?? ''))
        // The standard record page, like every other drill-down. The published
        // portal has no record-page route, so it keeps the panel.
        if (!window.location.pathname.startsWith('/published/')) {
          navigate(recordPagePath(orgId, appId, tableId, recordId))
          return { ok: true }
        }
        setDrillRecord({ tableId, recordId })
        setDrillOpen(true)
        return { ok: true }
      }
      case 'recordLabels': {
        const rawIds = params.ids
        if (!Array.isArray(rawIds)) throw new Error('Pike.recordLabels: expected an array of record ids')
        const tableId = await resolveTableId(String(params.table ?? ''))
        const ids = [...new Set(rawIds.filter((x) => x != null && x !== '').map(String))].slice(0, 500)
        if (!ids.length) return {}
        const field = params.field ? String(params.field) : null
        return await tablesApi.recordLabels(tableId, ids, field)
      }
      case 'fetch': {
        const path = String(params.path ?? '')
        if (!path.startsWith('/api/v1/')) {
          throw new Error('Pike.fetch: path must start with /api/v1/')
        }
        const opts = (params.opts ?? {}) as Record<string, unknown>
        const method = String(opts.method ?? 'GET').toUpperCase()
        const body = opts.body != null ? JSON.stringify(opts.body) : undefined
        const token = localStorage.getItem('pike_token')
        const headers: Record<string, string> = { 'Content-Type': 'application/json' }
        if (token) headers['Authorization'] = `Bearer ${token}`
        // Construct the backend URL: VITE_API_BASE_URL is either a full URL
        // (e.g. https://backend.example.com/api/v1) or a relative path (/api/v1).
        const apiBase = (import.meta.env.VITE_API_BASE_URL ?? '/api/v1') as string
        const apiOrigin = apiBase.startsWith('http') ? new URL(apiBase).origin : ''
        const url = apiOrigin + path
        let resp: Response
        try {
          resp = await fetch(url, { method, headers, body })
        } catch (err) {
          throw new Error(`Pike.fetch: network error — ${(err as Error).message}`)
        }
        let data: unknown = null
        try { data = await resp.json() } catch { /* non-JSON */ }
        return { ok: resp.ok, status: resp.status, data }
      }
      default:
        throw new Error(`Unsupported Pike method: ${method}`)
    }
  }, [orgId, appId, resolveTableId, resolveKbId, loadUserMap, user, navigate, onNavigatePage, onListPages, onBack, canGoBack])

  useEffect(() => {
    if (!brokerKey) return
    // Register every buffer, pending included (parity with the old pre-load
    // registration) — the visible outgoing frame keeps receiving fanouts and
    // pikeEmits during a swap. Capture the Window objects so cleanup can still
    // unregister after React has detached the elements.
    const wins: Window[] = []
    for (const f of frames) {
      const win = frameEls.current.get(f.key)?.contentWindow
      if (win) {
        brokerRegister(brokerKey, win)
        wins.push(win)
      }
    }
    return () => { for (const w of wins) brokerUnregister(brokerKey, w) }
  }, [brokerKey, frames])

  // Runtime errors the page reported, batched on their way to the backend.
  // Batched rather than sent per-error because a page that breaks usually
  // breaks several times in the same tick (an error, then the rejections of
  // every request it had in flight), and those belong in one report.
  const diagBuffer = useRef<PageDiagnosticEntry[]>([])
  const diagTimer = useRef<ReturnType<typeof setTimeout> | null>(null)

  const flushDiagnostics = useCallback(() => {
    diagTimer.current = null
    const batch = diagBuffer.current
    diagBuffer.current = []
    if (!targetId || batch.length === 0) return
    // Fire-and-forget: the api module swallows failures. Reporting that the
    // page is broken must never itself become a visible error.
    void pageDiagnosticsApi.report(appId, targetId, batch)
  }, [appId, targetId])

  // Anything still buffered when the frame goes away is the most interesting
  // batch there is — the user navigating off a page that just broke.
  useEffect(() => () => {
    if (diagTimer.current) clearTimeout(diagTimer.current)
    flushDiagnostics()
  }, [flushDiagnostics])

  useEffect(() => {
    async function onMessage(e: MessageEvent) {
      const data = e.data as { __pike?: boolean; dir?: string; id?: number; method?: string; params?: Record<string, unknown>; event?: string; payload?: unknown; entry?: PageDiagnosticEntry; px?: number } | undefined
      if (!data || data.__pike !== true) return
      // Route by source window: during a swap BOTH buffers are live senders —
      // the visible outgoing page keeps getting its calls serviced while the
      // incoming one boots. Anything else (foreign frames) is dropped, as before.
      let srcKey: string | null = null
      for (const [key, el] of frameEls.current) {
        if (el.contentWindow === e.source) { srcKey = key; break }
      }
      if (srcKey === null) return
      const win = e.source as Window
      // Page finished loading — hand it the current theme, register in broker,
      // and swap it in if it was the hidden pending buffer.
      if (data.dir === 'ready') {
        pushTheme()
        if (brokerKey) brokerRegister(brokerKey, win)
        promote(srcKey)
        // After registration, so anything the host emits in response lands.
        onReady?.()
        return
      }
      // The page reported a runtime failure. Collected even while the frame is
      // the hidden pending buffer — a page that dies during boot never becomes
      // visible, and that is exactly the case worth capturing.
      if (data.dir === 'diag') {
        if (targetId && data.entry && diagBuffer.current.length < 50) {
          diagBuffer.current.push(data.entry)
          if (!diagTimer.current) diagTimer.current = setTimeout(flushDiagnostics, 1500)
        }
        return
      }
      // The page measured itself. Ignored unless this host asked for it and
      // the report came from the frame currently on screen.
      if (data.dir === 'height') {
        if (autoHeight && srcKey === liveKeyRef.current
            && typeof data.px === 'number' && Number.isFinite(data.px) && data.px > 0) {
          setContentHeight(Math.min(AUTO_HEIGHT_MAX, Math.max(AUTO_HEIGHT_MIN, Math.ceil(data.px))))
        }
        return
      }
      // Cross-section publish — fan out to all siblings in the broker group.
      if (data.dir === 'publish') {
        if (brokerKey) brokerFanout(brokerKey, win, String(data.event ?? ''), data.payload ?? null)
        return
      }
      if (data.dir !== 'call') return
      let reply: Record<string, unknown>
      try {
        const result = await handleCall(data.method ?? '', data.params || {})
        reply = { __pike: true, dir: 'reply', id: data.id, result }
      } catch (err) {
        reply = { __pike: true, dir: 'reply', id: data.id, error: (err as Error)?.message ?? 'Pike call failed' }
      }
      try { win.postMessage(reply, '*') } catch { /* frame retired while the call was in flight */ }
    }
    window.addEventListener('message', onMessage)
    return () => window.removeEventListener('message', onMessage)
  }, [handleCall, pushTheme, brokerKey, onReady, promote, targetId, flushDiagnostics, autoHeight])

  return (
    <>
      {/* The consumer className sizes the wrapper; both buffers fill it
          absolutely so the hidden one has a real box (Leaflet measures it).
          Frames are appended in chronological order and never reordered —
          moving an iframe in the DOM would reload it — and a later positioned
          sibling paints on top, so the fresh frame covers the retiring one
          during the brief post-swap overlap without any z-index. */}
      <div
        className={cn('relative', className ?? 'w-full h-full border-0 bg-background')}
        // Auto-height: the page drives the box. Until the first report there is
        // nothing to go on, so fall back to the className — a frame that never
        // reports (an old cached doc, a page wedged before the shim ran) keeps
        // whatever height the host would have given it rather than collapsing
        // to zero and showing nothing at all.
        // minHeight 0: the host's placeholder min-height (shown until the first
        // report) must not keep a short section tall once it has measured itself.
        style={autoHeight && contentHeight ? { height: contentHeight, minHeight: 0 } : undefined}
      >
        {frames.map((f) => (
          <iframe
            key={f.key}
            ref={(el) => {
              if (el) frameEls.current.set(f.key, el)
              else frameEls.current.delete(f.key)
            }}
            title={title ?? 'Custom page'}
            sandbox="allow-scripts"
            srcDoc={f.doc}
            onLoad={() => promote(f.key)}
            className={cn('absolute inset-0 h-full w-full border-0', f.status === 'pending' && 'invisible')}
          />
        ))}
      </div>
      {drillRecord && (
        <RecordDetailPanel
          tableId={drillRecord.tableId}
          recordId={drillOpen ? drillRecord.recordId : null}
          orgId={orgId}
          onClose={() => setDrillOpen(false)}
        />
      )}
      {preview && (
        <FilePreviewModal
          open
          src={preview.src}
          fileName={preview.name}
          appId={appId}
          onClose={() => setPreview(null)}
        />
      )}
    </>
  )
}
