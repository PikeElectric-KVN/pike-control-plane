# The published portal

This is the contract for what an end user sees around an app's pages at its published URL
(`/published/{orgId}/{appId}/{pageId?}`): which navigation the portal draws, which page it opens
on, which header controls it shows, and how a **shell page** can replace all of it with chrome the
app authors itself.

If the code and this document disagree, the code is the bug. The behaviour described here is
implemented in [`portalConfig.ts`](../frontend/src/pages/published/portalConfig.ts) (the settings
and their defaults), [`PublishedPortal.tsx`](../frontend/src/pages/published/PublishedPortal.tsx)
(the rendering) and [`CustomPageFrame.tsx`](../frontend/src/components/custom-page/CustomPageFrame.tsx)
(the shell's bridge to the portal).

---

## 1. Where the settings live

Everything on this page is one key on the app row:

```jsonc
// apps.config
{
  "offline_enabled": false,
  "filter_chain": [...],
  "portal": {              // ← this document
    "nav_mode": "tabs",
    "home_page_id": "…"
  }
}
```

Two consequences follow from that choice, and both matter:

- **Settings apply immediately.** The portal already loads the live app row, so a change takes
  effect on the next portal load with **no republish**. This matches `offline_enabled` and
  `filter_chain`.
- **Settings are NOT versioned with the published snapshot.** Publishing an app snapshots its
  pages, not its app config, so a `home_page_id` or `shell_page_id` can name a page that is not in
  the *currently published* snapshot — deleted, renamed away, or added since. Every id is therefore
  resolved defensively and **falls back**; none of them can blank the portal.

### Who writes it

| Writer | Where |
| --- | --- |
| The author, directly | App Settings → **Published Portal** ([`PortalSettingsCard.tsx`](../frontend/src/components/published/PortalSettingsCard.tsx)) |
| The author, in passing | The Home button on a page card in Pages ([`DashboardsPage.tsx`](../frontend/src/pages/dashboards/DashboardsPage.tsx)) |
| The AI builder | `ai_builder.configure_portal`, and `ai_builder.create_custom_page(variant="shell")` |

---

## 2. The schema

Every key is optional, and **every default is the portal's original behaviour**. An app whose
`config` has no `portal` key — which is every app that existed before this feature — renders
exactly as it always did.

| Key | Type | Default | Meaning |
| --- | --- | --- | --- |
| `nav_mode` | `"sidebar" \| "tabs" \| "none"` | `"sidebar"` | How the portal lists its pages (§3) |
| `home_page_id` | `string \| null` | `null` | The page the portal opens on (§4) |
| `shell_page_id` | `string \| null` | `null` | A custom page drawn as chrome around every page (§6) |
| `shell_position` | `"top" \| "left"` | `"top"` | A band above the page, or a rail beside it |
| `shell_size` | `number` | `64` | Band height / rail width in px, clamped to **32–320** |
| `show_search` | `boolean` | `true` | The search button **and** its `⌘K` / `Ctrl-K` shortcut |
| `show_notifications` | `boolean` | `true` | The bell, its unread badge, and the notifications view |
| `show_ai_chat` | `boolean` | `true` | The floating assistant bubble and its panel |
| `show_theme_toggle` | `boolean` | `true` | The per-user theme picker |
| `show_all_apps` | `boolean` | `true` | The link back to the portal's app list |
| `show_version_badge` | `boolean` | `true` | The published version number beside the app name |
| `show_breadcrumb` | `boolean` | `true` | The trail above the page (§5.1) |

`readPortalConfig()` **coerces rather than validates**: it runs on every portal render and must
never throw, whatever ended up in the JSON column. A `nav_mode` of `"Sidebar"` or `7` falls back to
`"sidebar"`; a `shell_size` of `"900"` clamps to 320; a `shell_size` of `null` falls back to 64
(not to the minimum). Hand-editing the column cannot produce a portal that fails to render.

---

## 3. Navigation modes

### `sidebar` (default)

A 220px collapsible list down the left — one entry per visible page, with the page's icon. On a
screen narrower than 768px it behaves as a drawer: choosing a page closes it. This is the portal
as it has always looked, and it stays the default.

### `tabs`

The sidebar and its collapse button are not rendered. Pages become a horizontal strip in the
existing header, between the app name and the header actions, with the same icons and the same
active styling. The strip scrolls horizontally rather than wrapping, so it stays one row at 390px.

Best below about six pages. Past that the strip is mostly scrolling, and the sidebar reads better.

### `none`

Neither. The header keeps the app name and its actions and nothing else. Intended for a portal
with one real page, or one whose pages navigate to each other — a page is still reachable by URL,
by a widget drill-down, and by `Pike.navigate()` from a custom page.

### What is common to all three

- **Hidden pages** (`layout.hidden`, see [`pageLayout.ts`](../frontend/src/pages/dashboards/pageLayout.ts))
  are left out of navigation in every mode, exactly as before. `hidden` is not access control — the
  page still renders for anyone with its URL.
- **The shell page is never a destination.** It is filtered out of the sidebar, the tab strip,
  search, and the home-page candidates, so it can never render as the page inside itself.
- **The global context filter survives.** An app with a `filter_chain` shows its filter pickers in
  the sidebar under `sidebar`, and as a horizontal strip under the header under `tabs` and `none` —
  turning the sidebar off must not silently change which records the app's widgets show.

---

## 4. The home page

Without `home_page_id`, `/published/{org}/{app}` redirects to the first visible page in snapshot
order — so "home" is whichever page happens to sort first, and it moves when pages are renamed or
reordered. Setting it pins that down.

Resolution, in order:

1. the page whose id is `home_page_id`, **if** it is in the published snapshot and is not the shell;
2. otherwise the first page that is not hidden and not the shell;
3. otherwise no redirect — the portal renders its empty state.

Two details worth knowing:

- **A hidden page may be the home page.** `hidden` means "not advertised in navigation", and an
  author naming it home is an explicit choice, so rule 1 resolves against all snapshot pages rather
  than the navigable ones.
- **Deleting the home page is safe.** It simply stops matching rule 1 and rule 2 takes over.

---

## 5. Hiding header controls

Each `show_*` key removes one control, for portals that do not need it. Two have effects past the
button itself:

- `show_search: false` also disables the `⌘K` / `Ctrl-K` shortcut. Leaving the shortcut live would
  open a panel the user has no other way to reach or dismiss from the header.
- `show_notifications: false` also makes the notifications view unreachable: opening its URL
  directly renders the portal's empty state instead of the panel.

None of these are permissions. Hiding the All-apps link does not stop a user from typing another
app's URL; use roles for that.

### 5.1 The breadcrumb

Every move inside the portal — a tab, a sidebar entry, a chart drilling into a filtered page, a row
opening its record page, `Pike.navigate()` — is a router **push**, so the browser's own Back has
always retraced them. What was missing was an on-screen way to do it: an installed PWA, a kiosk
browser and most tablets show no browser chrome at all, which leaves a drilled-into record page
with no exit except the sidebar — and under `tabs` or `none`, no exit at all.

The **breadcrumb** (`show_breadcrumb`, on by default) is that exit. It sits in a slim band at the
top of the page area — below the header **and below a shell band**, so it frames custom and shell
pages too — and it shows where the user has been:

```
Work Orders  ›  Work Order Detail
^ clickable     ^ current page
```

A breadcrumb rather than a Back button because it says *where* it goes, it can skip more than one
step, and it is on the page rather than hidden in the chrome.

**How the trail is built** (`frontend/src/components/layout/NavTrail.tsx`):

- Crumbs are keyed on React Router's history depth (`history.state.idx`), so browser Back/Forward,
  a crumb click and `Pike.back()` all rewind the trail rather than extending it.
- Landing somewhere already on the trail **truncates** to it. A → B → A reads "Work Orders", never
  "Work Orders › Detail › Work Orders": a breadcrumb must not offer two routes to the same place.
- Each crumb stores `pathname + search`, so anything in the URL — `?record=`, `?filters=`, a
  `Pike.navigate` params bag — comes back with it. **Filter state a user typed into a grid's filter
  row is React state, not URL state, and is not restored** — the same as before, when Back was the
  only way home.
- The trail is mirrored into `sessionStorage`, so a reload does not blank it. The history entries
  survive a reload, so the crumbs must too.
- It is capped at five crumbs; the oldest fall off the front.
- The first crumb is always the **home page**, even on a cold deep link with no history behind it.
  That crumb is *pushed* rather than stepped back to, because there is no entry to return to.
- An **open notifications panel** ends the trail as a plain label; clicking the page crumb closes
  it rather than navigating.
- **Nothing renders for a single crumb**, so a portal sitting on its home page keeps the height it
  had before this existed.

A custom or shell page can still drive the same navigation itself through `Pike.back()` /
`Pike.canGoBack()` (§6) — but it rarely needs to, since the breadcrumb already frames it.

---

## 6. The shell page

A **shell** is one custom (AI-built) page rendered as live chrome around every other page:

```
shell_position: "top"                shell_position: "left"
┌──────── header ────────┐           ┌──────── header ────────┐
├─ shell  (height = N) ──┤           ├────────┬───────────────┤
├────────────────────────┤           │ shell  │   the page    │
│        the page        │           │ (w =N) │               │
└────────────────────────┘           └────────┴───────────────┘
```

It exists so an app can have its own branded header or navigation **authored once**, instead of
each custom page baking the same markup in and drifting apart the moment one is edited.

### Rules

- The shell must be a page with `page_kind === "custom"`. Pointing `shell_page_id` at a standard
  widget page is ignored, and the portal renders normally.
- Its content comes from the **published snapshot**, like every other page: editing the shell
  without publishing does not change the live portal.
- While a shell is set, `nav_mode` is **ignored** — the shell is the navigation. The value is still
  stored, so clearing the shell restores it.
- The shell is hidden from navigation and cannot be chosen as the home page.
- **The shell frame is never reloaded on navigation.** It is mounted with a stable key, its own
  published content, and no `params`, so its `srcDoc` memo stays stable while the page beside it
  changes. Any state it holds — an open menu, a scroll position, a search box — survives. That is
  also why the active page arrives as an event rather than as a prop.

### The contract

Calls from the Pike SDK every custom page gets:

```js
const pages = await Pike.listPages()
// [{ id, name }] — the PUBLISHED, navigable pages, with the shell itself excluded.
// In the portal this is served from the snapshot: no request, works offline, and
// needs no designer-scoped access.

Pike.navigate(pageId)
// Routes the portal. Stays under /published/. Never use an <a href> — the frame is
// a null-origin sandbox, so a link either does nothing or escapes the portal.

Pike.back()                  // -> { ok: true } | { ok: false }
await Pike.canGoBack()       // -> true | false
// One step back through the portal's own history — the counterpart to navigate.
// `{ ok: false }` means there was nowhere to go and nothing happened, so this is
// safe to call blind. Never history.back(): from a null-origin sandbox that walks
// the user out of the portal.

Pike.subscribe('pike:page', ({ id, name, canBack }) => { /* … */ })
// The active page changed. Emitted when the shell reports ready, and on every
// navigation after that. `id` is null when no page is open. `canBack` is the same
// answer as Pike.canGoBack() — it rides along so a shell can keep its own back
// control in sync without polling.
```

Subscribe **before** the first `listPages()` call: the portal emits the current page as soon as the
frame registers, so a shell that mounts mid-session is not left with nothing highlighted.

A shell **does not need a back control of its own**: the breadcrumb (§5.1) renders below the shell
band and above the page, so a drilled-into page is framed by it whether or not a shell is set. The
example below includes one anyway, to show the API — if you keep it, toggle it with `visibility` or
`disabled` rather than `display: none`, so the band's layout does not jump each time it comes and
goes.

Outside the portal these two behave the same way, with one difference: the host's "inside the app"
is the whole SPA session rather than the portal, so back is refused only at the session's very
first entry (`history.state.idx === 0`), where it would leave the site.

### A worked example

A top band with the app's name on the left and a button per page on the right. Paste into a custom
page's HTML / CSS / JS sections, then set it as the shell.

```html
<div class="pk-embed shell">
  <button id="back" class="pk-btn pk-btn-ghost pk-btn-sm" title="Back">←</button>
  <div class="brand">Northwind</div>
  <nav id="nav"></nav>
</div>
```

```css
.shell { display: flex; align-items: center; gap: 12px; height: 100%; padding: 0 12px;
         background: var(--pk-card); color: var(--pk-card-foreground); }
.brand { font-weight: 600; white-space: nowrap; }
/* visibility, not display: the brand must not slide as Back comes and goes. */
#back { visibility: hidden; }
#nav { display: flex; gap: 4px; margin-left: auto; overflow-x: auto; }
#nav button.active { background: var(--pk-primary); color: var(--pk-primary-foreground); }
```

```js
let activeId = null

function paint() {
  document.querySelectorAll('#nav button').forEach((b) => {
    b.classList.toggle('active', b.dataset.id === activeId)
  })
}

document.getElementById('back').onclick = () => Pike.back()

// Subscribe first: the portal announces the current page the moment we're ready.
Pike.subscribe('pike:page', function (p) {
  activeId = p && p.id
  document.getElementById('back').style.visibility = p && p.canBack ? 'visible' : 'hidden'
  paint()
})

;(async function init() {
  const nav = document.getElementById('nav')
  for (const page of await Pike.listPages()) {
    const b = document.createElement('button')
    b.className = 'pk-btn pk-btn-ghost pk-btn-sm'
    b.textContent = page.name
    b.dataset.id = page.id
    b.onclick = () => Pike.navigate(page.id)   // not an <a href>
    nav.appendChild(b)
  }
  paint()   // the event may have arrived before the buttons existed
})()
```

The whole page is a fixed band, so: no `pk-page` wrapper, no `100vh`, no page title, and no page
content of its own — the user's actual page renders below it.

---

## 7. Building one with the AI builder

| Ask | Tool |
| --- | --- |
| "open on the Dashboard page", "hide the sidebar", "turn off the AI chat" | `ai_builder.configure_portal` |
| "give the portal a branded header with our nav" | `ai_builder.create_custom_page(variant="shell")` |
| refining an existing shell | `ai_builder.update_custom_page` — the variant is inferred from the app's `shell_page_id`, so a shell keeps being refined under the shell rules |

`create_custom_page(variant="shell")` does three things in one call: generates the page under the
shell prompt rules ([`_SHELL_OVERRIDES`](../backend/app/services/custom_page_service.py)), marks it
`layout.hidden`, and sets `config.portal.shell_page_id`. No follow-up `configure_portal` is needed.

`configure_portal` accepts `home_page` / `shell_page` as a page **name or id**, resolved within the
app — an id belonging to another app is rejected rather than stored. Pass `""` to clear either one.
Only the keys you pass change, so it is safe to call repeatedly.

---

## 8. Checklist for changing this

- **Add a setting** → add it to `PortalConfig` in [`types/app.ts`](../frontend/src/types/app.ts),
  give it a default in `PORTAL_DEFAULTS` and coercion in `readPortalConfig`, render a control for it
  in `PortalSettingsCard`, and — if the AI builder should reach it — add it to `configure_portal`'s
  handler and input schema plus a migration that re-seeds `SYSTEM_TOOLS`.
- **Never let a missing id blank the portal.** Config is not versioned with the snapshot, so every
  id must resolve defensively and fall back.
- **Anything that can hide a region needs its content rehomed, not dropped.** The horizontal filter
  strip exists because `nav_mode: "tabs" | "none"` would otherwise have taken the global context
  filter away with the sidebar.
