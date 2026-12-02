/**
 * The design system injected into every AI-built custom page / section.
 *
 * WHY THIS EXISTS
 * ---------------
 * Custom pages render in a null-origin sandboxed iframe (see `CustomPageFrame`),
 * so they inherit NOTHING from the host app — not the fonts, not Tailwind, not
 * the `ui/*` primitives. Before this module the frame injected ~10 lines of CSS
 * (a box-sizing reset and scrollbars), which meant the generating model had to
 * hand-roll a button, card, table and input from scratch on every page. It did
 * that differently every time, and default browser `<table>` / `<select>` chrome
 * showed through — the reason generated pages read as dated next to the app.
 *
 * So we ship the model a real component layer. The classes below deliberately
 * MIRROR the React primitives in `components/ui/*` (button.tsx, card.tsx,
 * input.tsx, badge.tsx, empty-state.tsx) so an AI page and a hand-written page
 * are visually the same system. `custom_page_service.py`'s DESIGN SYSTEM prompt
 * section documents these class names to the model — the two must be kept in
 * sync: if you rename or add a class here, update that prompt.
 *
 * Everything is built on the `--pk-*` custom properties the frame derives from
 * the app's live theme, so pages recolour automatically across all 12 themes and
 * on theme switch. Nothing here hardcodes a colour.
 *
 * TWO FORMS OF EACH COLOUR: `themeCss` emits both `--pk-primary` (a complete
 * `hsl(...)` value, what generated pages should use) and `--primary` (the bare
 * `"H S% L%"` triplet, exactly as index.css declares it). Rules below that need
 * a translucent colour use the triplet — `hsl(var(--primary) / 0.9)` — because
 * you cannot add an alpha channel to an already-resolved `hsl()` string. This is
 * the same trick Tailwind's `bg-primary/90` uses in the host app, and it avoids
 * depending on `color-mix()`.
 *
 * This is emitted INSIDE `<style id="pike-theme">`, which is injected BEFORE the
 * page's own CSS — so a page can still override any of it. That override
 * contract predates this module and must be preserved.
 */

/** Absolute font URLs — the iframe is null-origin, so relative paths are unsafe. */
function fontFaceCss(origin: string): string {
  const latin = 'U+0000-00FF,U+0131,U+0152-0153,U+02BB-02BC,U+02C6,U+02DA,U+02DC,U+0304,U+0308,U+0329,U+2000-206F,U+20AC,U+2122,U+2191,U+2193,U+2212,U+2215,U+FEFF,U+FFFD'
  const latinExt = 'U+0100-02BA,U+02BD-02C5,U+02C7-02CC,U+02CE-02D7,U+02DD-02FF,U+0304,U+0308,U+0329,U+1D00-1DBF,U+1E00-1E9F,U+1EF2-1EFF,U+2020,U+20A0-20AB,U+20AD-20C0,U+2113,U+2C60-2C7F,U+A720-A7FF'
  return `
@font-face{font-family:'Inter';font-style:normal;font-weight:300 700;font-display:swap;src:url('${origin}/fonts/inter-latin.woff2') format('woff2');unicode-range:${latin};}
@font-face{font-family:'Inter';font-style:normal;font-weight:300 700;font-display:swap;src:url('${origin}/fonts/inter-latin-ext.woff2') format('woff2');unicode-range:${latinExt};}
@font-face{font-family:'JetBrains Mono';font-style:normal;font-weight:400 500;font-display:swap;src:url('${origin}/fonts/jetbrains-mono-latin.woff2') format('woff2');unicode-range:${latin};}`
}

/** Reset + document defaults. `scheme` drives native control rendering. */
function resetCss(scheme: 'light' | 'dark'): string {
  return `
*{box-sizing:border-box;}
/* Generated pages toggle visibility with el.hidden = true — it is the obvious
   thing to reach for and the model uses it constantly. But the hidden attribute
   is only a UA-stylesheet display:none, so ANY author rule setting display on
   the same element silently defeats it: a loading skeleton whose wrapper class
   says display:flex stays on screen forever while the real content renders
   underneath it. !important is the only thing that survives that, and it is the
   standard reset — normalize.css and Tailwind preflight both do this. The one
   deliberate exception to the "a page can override anything here" contract
   documented above: hidden means "not relevant", so no page has a legitimate
   reason to want a hidden element painted. */
[hidden]{display:none !important;}
html,body{margin:0;min-height:100%;}
html{background:var(--pk-background);color-scheme:${scheme};}
body{min-height:100vh;background:var(--pk-background);color:var(--pk-foreground);font-family:Inter,ui-sans-serif,system-ui,-apple-system,"Segoe UI",sans-serif;font-size:14px;line-height:1.5;-webkit-font-smoothing:antialiased;text-rendering:optimizeLegibility;}
code,pre,.pk-mono{font-family:'JetBrains Mono',ui-monospace,SFMono-Regular,Menlo,monospace;}
/* Themed scrollbars so the section's scroll follows the app theme.
   Firefox uses scrollbar-color; WebKit/Blink use ::-webkit-scrollbar-*. */
*{scrollbar-color:var(--pk-border) transparent;scrollbar-width:thin;}
::-webkit-scrollbar{width:12px;height:12px;}
::-webkit-scrollbar-track{background:transparent;}
::-webkit-scrollbar-thumb{background:var(--pk-border);border-radius:8px;border:3px solid var(--pk-background);}
::-webkit-scrollbar-thumb:hover{background:var(--pk-muted-foreground);}
::selection{background:var(--pk-primary);color:var(--pk-primary-foreground);}
:focus-visible{outline:none;box-shadow:0 0 0 2px var(--pk-background),0 0 0 4px var(--pk-ring);}
@media (prefers-reduced-motion:reduce){*{animation-duration:.01ms !important;animation-iteration-count:1 !important;transition-duration:.01ms !important;}}`
}

/**
 * The component layer. Class names are prefixed `pk-` so they can never collide
 * with whatever the generated page names its own classes.
 */
const COMPONENT_CSS = `
/* ── Layout ──────────────────────────────────────────────────────────────── */
.pk-page{padding:24px;max-width:1280px;margin:0 auto;}
/* A Section is embedded in a host page's widget card, which already supplies the
   framing, the padding and the name — so it gets none of pk-page's gutter,
   max-width or centering. */
.pk-embed{padding:0;width:100%;}
.pk-stack{display:flex;flex-direction:column;gap:16px;}
.pk-row{display:flex;align-items:center;gap:8px;}
.pk-grid{display:grid;gap:16px;grid-template-columns:repeat(auto-fit,minmax(240px,1fr));}
.pk-toolbar{display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;margin-bottom:16px;}
.pk-spacer{flex:1 1 auto;}

/* ── Typography ──────────────────────────────────────────────────────────── */
.pk-h1{font-size:24px;font-weight:600;letter-spacing:-.02em;line-height:1.25;margin:0;}
.pk-h2{font-size:18px;font-weight:600;letter-spacing:-.01em;line-height:1.3;margin:0;}
.pk-h3{font-size:15px;font-weight:600;line-height:1.4;margin:0;}
.pk-muted{color:var(--pk-muted-foreground);}
.pk-small{font-size:12px;}
.pk-num{font-variant-numeric:tabular-nums;font-feature-settings:"tnum";}

/* ── Card ── mirrors ui/card.tsx ─────────────────────────────────────────── */
.pk-card{background:var(--pk-card);color:var(--pk-card-foreground);border:1px solid var(--pk-border);border-radius:var(--pk-radius);box-shadow:var(--pk-shadow-sm);}
.pk-card-header{display:flex;flex-direction:column;gap:6px;padding:16px 16px 8px;}
.pk-card-title{font-size:15px;font-weight:600;letter-spacing:-.01em;line-height:1.2;margin:0;}
.pk-card-desc{font-size:13px;color:var(--pk-muted-foreground);margin:0;}
.pk-card-body{padding:16px;}
.pk-card-header+.pk-card-body{padding-top:8px;}
.pk-card-footer{display:flex;align-items:center;gap:8px;padding:0 16px 16px;}

/* ── Stat tile ── for KPI rows ───────────────────────────────────────────── */
.pk-stat{background:var(--pk-card);border:1px solid var(--pk-border);border-radius:var(--pk-radius);box-shadow:var(--pk-shadow-sm);padding:16px;display:flex;flex-direction:column;gap:4px;}
.pk-stat-label{font-size:12px;font-weight:500;color:var(--pk-muted-foreground);text-transform:uppercase;letter-spacing:.04em;}
.pk-stat-value{font-size:28px;font-weight:600;letter-spacing:-.02em;line-height:1.1;font-variant-numeric:tabular-nums;}
.pk-stat-delta{font-size:12px;font-weight:500;}
.pk-stat-delta.up{color:var(--pk-success);}
.pk-stat-delta.down{color:var(--pk-destructive);}

/* ── Button ── mirrors ui/button.tsx buttonVariants ──────────────────────── */
.pk-btn{display:inline-flex;align-items:center;justify-content:center;gap:8px;height:36px;padding:0 16px;border:1px solid transparent;border-radius:calc(var(--pk-radius) - 2px);background:transparent;color:var(--pk-foreground);font:inherit;font-size:14px;font-weight:500;line-height:1;cursor:pointer;user-select:none;white-space:nowrap;transition:background-color var(--pk-duration-fast,120ms) var(--pk-ease-out,ease),color var(--pk-duration-fast,120ms) var(--pk-ease-out,ease),border-color var(--pk-duration-fast,120ms) var(--pk-ease-out,ease);}
.pk-btn:disabled{opacity:.5;pointer-events:none;}
.pk-btn-primary{background:var(--pk-primary);color:var(--pk-primary-foreground);}
.pk-btn-primary:hover{background:hsl(var(--primary) / 0.9);}
.pk-btn-secondary{background:var(--pk-secondary);color:var(--pk-secondary-foreground);}
.pk-btn-secondary:hover{background:hsl(var(--secondary) / 0.8);}
.pk-btn-outline{border-color:var(--pk-border);color:var(--pk-foreground);}
.pk-btn-outline:hover{background:var(--pk-secondary);}
.pk-btn-ghost:hover{background:var(--pk-secondary);}
.pk-btn-destructive{background:var(--pk-destructive);color:var(--pk-destructive-foreground);}
.pk-btn-destructive:hover{background:hsl(var(--destructive) / 0.9);}
.pk-btn-sm{height:28px;padding:0 12px;font-size:12px;}
.pk-btn-lg{height:44px;padding:0 24px;}
.pk-btn-icon{width:36px;padding:0;}

/* ── Form controls ── mirrors ui/input.tsx ───────────────────────────────── */
.pk-field{display:flex;flex-direction:column;gap:6px;}
.pk-label{font-size:14px;font-weight:500;color:var(--pk-foreground);}
.pk-input,.pk-select,.pk-textarea{width:100%;background:var(--pk-background);color:var(--pk-foreground);border:1px solid var(--pk-input);border-radius:calc(var(--pk-radius) - 2px);font:inherit;font-size:14px;transition:border-color var(--pk-duration-fast,120ms) var(--pk-ease-out,ease);}
.pk-input,.pk-select{height:36px;padding:0 12px;}
.pk-textarea{min-height:80px;padding:8px 12px;resize:vertical;}
.pk-input::placeholder,.pk-textarea::placeholder{color:var(--pk-muted-foreground);}
.pk-input:disabled,.pk-select:disabled,.pk-textarea:disabled{opacity:.5;cursor:not-allowed;}
.pk-input.error,.pk-select.error,.pk-textarea.error{border-color:var(--pk-destructive);}
.pk-error{font-size:12px;color:var(--pk-destructive);}
.pk-hint{font-size:12px;color:var(--pk-muted-foreground);}
/* Strip native select chrome — the OS-drawn arrow is the single loudest
   "unstyled form" tell. Chevron is an inline SVG tinted via currentColor. */
.pk-select{appearance:none;-webkit-appearance:none;padding-right:32px;background-image:url("data:image/svg+xml;charset=utf-8,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 16 16' fill='none' stroke='%23888' stroke-width='1.6' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='m4 6 4 4 4-4'/%3E%3C/svg%3E");background-repeat:no-repeat;background-position:right 10px center;background-size:16px;}
.pk-checkbox,.pk-radio{width:16px;height:16px;accent-color:var(--pk-primary);cursor:pointer;}

/* ── Table ── flat, border-bottom rows, sticky header ────────────────────── */
.pk-table-wrap{border:1px solid var(--pk-border);border-radius:var(--pk-radius);overflow:auto;background:var(--pk-card);}
.pk-table{width:100%;border-collapse:separate;border-spacing:0;font-size:14px;}
.pk-table thead th{position:sticky;top:0;z-index:1;background:var(--pk-surface);color:var(--pk-muted-foreground);font-size:12px;font-weight:600;text-transform:uppercase;letter-spacing:.04em;text-align:left;padding:10px 12px;border-bottom:1px solid var(--pk-border);white-space:nowrap;}
.pk-table tbody td{padding:10px 12px;border-bottom:1px solid var(--pk-border);vertical-align:middle;}
.pk-table tbody tr:last-child td{border-bottom:none;}
.pk-table tbody tr{transition:background-color var(--pk-duration-fast,120ms) var(--pk-ease-out,ease);}
.pk-table tbody tr:hover{background:hsl(var(--muted) / 0.5);}
.pk-table .num,.pk-table td.num,.pk-table th.num{text-align:right;font-variant-numeric:tabular-nums;font-feature-settings:"tnum";}
.pk-table.pk-compact thead th,.pk-table.pk-compact tbody td{padding:6px 10px;}

/* ── Badge ── mirrors ui/badge.tsx ───────────────────────────────────────── */
.pk-badge{display:inline-flex;align-items:center;gap:4px;border-radius:9999px;padding:2px 8px;font-size:12px;font-weight:500;line-height:1.4;background:hsl(var(--primary) / 0.2);color:var(--pk-primary);}
.pk-badge-secondary{background:var(--pk-secondary);color:var(--pk-secondary-foreground);}
.pk-badge-success{background:hsl(var(--success) / 0.2);color:var(--pk-success);}
.pk-badge-warning{background:hsl(var(--warning) / 0.2);color:var(--pk-warning);}
.pk-badge-destructive{background:hsl(var(--destructive) / 0.2);color:var(--pk-destructive);}
.pk-badge-info{background:hsl(var(--info) / 0.2);color:var(--pk-info);}
.pk-badge-outline{background:transparent;color:var(--pk-foreground);box-shadow:inset 0 0 0 1px var(--pk-border);}

/* ── Loading ── skeletons, never a spinner ───────────────────────────────── */
.pk-skeleton{position:relative;overflow:hidden;background:var(--pk-muted);border-radius:calc(var(--pk-radius) - 4px);height:14px;}
.pk-skeleton::after{content:"";position:absolute;inset:0;transform:translateX(-100%);background:linear-gradient(90deg,transparent,hsl(var(--foreground) / 0.08),transparent);animation:pk-shimmer 1.6s infinite;}
@keyframes pk-shimmer{100%{transform:translateX(100%);}}
.pk-skeleton-text{height:12px;margin:6px 0;}
.pk-skeleton-title{height:20px;width:40%;margin-bottom:12px;}

/* ── Empty state ── mirrors ui/empty-state.tsx ───────────────────────────── */
.pk-empty{display:flex;flex-direction:column;align-items:center;justify-content:center;text-align:center;padding:64px 24px;gap:4px;}
.pk-empty-icon{display:flex;align-items:center;justify-content:center;width:64px;height:64px;border-radius:9999px;background:var(--pk-muted);color:var(--pk-muted-foreground);margin-bottom:12px;}
.pk-empty-icon svg{width:28px;height:28px;}
.pk-empty-title{font-size:15px;font-weight:600;}
.pk-empty-desc{font-size:13px;color:var(--pk-muted-foreground);max-width:24rem;margin-bottom:12px;}

/* ── Feedback ────────────────────────────────────────────────────────────── */
.pk-alert{display:flex;gap:10px;padding:12px 14px;border-radius:calc(var(--pk-radius) - 2px);border:1px solid var(--pk-border);background:var(--pk-card);font-size:13px;}
.pk-alert-error{border-color:hsl(var(--destructive) / 0.4);background:hsl(var(--destructive) / 0.1);color:var(--pk-destructive);}
.pk-alert-success{border-color:hsl(var(--success) / 0.4);background:hsl(var(--success) / 0.1);color:var(--pk-success);}
.pk-divider{height:1px;background:var(--pk-border);border:0;margin:16px 0;}

/* ── Map ──────────────────────────────────────────────────────────────────── */
/* Leaflet is injected into the frame only when the page asks for it (see
   \`needsLeaflet\` in CustomPageFrame). Its own stylesheet handles the panes and
   controls; this gives the container a size — a Leaflet element with no height
   renders as a 0px sliver, which is the single most common way a hand-written
   map "doesn't work" — and repaints the chrome in theme tokens so a light
   attribution bar doesn't sit on a dark page. */
.pk-map{height:420px;width:100%;border-radius:calc(var(--pk-radius) - 2px);border:1px solid var(--pk-border);overflow:hidden;background:var(--pk-muted);}
.pk-map .leaflet-container{height:100%;width:100%;font:inherit;background:var(--pk-muted);}
.pk-map .leaflet-control-attribution{background:hsl(var(--card) / 0.85);color:var(--pk-muted-foreground);font-size:10px;}
.pk-map .leaflet-control-attribution a{color:var(--pk-muted-foreground);}
.pk-map .leaflet-bar a{background:var(--pk-card);color:var(--pk-foreground);border-bottom-color:var(--pk-border);}
.pk-map .leaflet-bar a:hover{background:var(--pk-muted);}
.pk-map .leaflet-popup-content-wrapper,.pk-map .leaflet-popup-tip{background:var(--pk-popover);color:var(--pk-popover-foreground);box-shadow:var(--pk-shadow-md);}

/* ── Responsive ──────────────────────────────────────────────────────────── */
@media (max-width:640px){
  .pk-page{padding:16px;}
  .pk-grid{grid-template-columns:1fr;}
  .pk-toolbar{align-items:stretch;flex-direction:column;}
}`

/**
 * Full stylesheet injected into the frame: `@font-face` + reset + components.
 * The caller prepends the `--pk-*` token block (see `themeCss` in
 * `CustomPageFrame`), which everything here reads from.
 */
export function customPageBaseCss(scheme: 'light' | 'dark', origin: string): string {
  return fontFaceCss(origin) + resetCss(scheme) + COMPONENT_CSS
}
