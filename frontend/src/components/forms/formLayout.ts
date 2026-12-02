/** Layout and feedback helpers shared by the two form renderers: the
 *  full-page `FormEntryPage` and the row-popup `FormPopupModal`. Those two are
 *  near-duplicate renderers, so anything that has to look and behave the same
 *  in both lives here instead of being copied and drifting apart.
 */
import { useEffect, useRef } from 'react'

// ── Responsive layout ────────────────────────────────────────────────────────

/** The form body grid. One column on a phone, two on a tablet, four on a
 *  desktop. The builder lays fields out on a fixed 4-column grid, which meant
 *  a `col_span: 1` field rendered at a quarter of a 375px viewport — unusable
 *  in a product that ships a published PWA. */
export const FORM_GRID_CLASS = 'grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4'

/** Span classes per configured `col_span`, stepping up with the breakpoint.
 *  Written out as complete literal strings on purpose: Tailwind scans source
 *  text, so an interpolated `col-span-${n}` never reaches the stylesheet. */
const COL_SPAN_CLASS: Record<number, string> = {
  1: 'col-span-1',
  2: 'col-span-1 sm:col-span-2',
  3: 'col-span-1 sm:col-span-2 lg:col-span-3',
  4: 'col-span-1 sm:col-span-2 lg:col-span-4',
}

/** Full width below `lg` regardless of the configured span — a multi-line
 *  editor or a file dropzone squeezed into a quarter column is worse than no
 *  layout control at all. */
const FULL_WIDTH_TYPES = new Set(['textarea', 'rich_text', 'file', 'svg', 'multi_select'])

/** Grid-span classes for one field. */
export function fieldColClass(colSpan?: number | null, fieldType?: string | null): string {
  if (fieldType && FULL_WIDTH_TYPES.has(fieldType)) return COL_SPAN_CLASS[4]
  return COL_SPAN_CLASS[colSpan ?? 4] ?? COL_SPAN_CLASS[4]
}

/** Marker for a field whose value differs from what's stored. Deliberately the
 *  same vocabulary the DataGrid uses for a pending cell
 *  (`border-l-2 border-warning`), so "unsaved" looks identical on both
 *  surfaces. Sits on the field wrapper rather than the label so pickers and
 *  file fields — which render their own label markup — are marked too. */
export const DIRTY_FIELD_CLASS = 'border-l-2 border-warning -ml-2 pl-2'

// ── Unsaved-work guard ───────────────────────────────────────────────────────

/** Native tab-close / reload prompt while the form holds unsaved work. The
 *  DataGrid has had one of these for a while; the form holds exactly the same
 *  kind of work and had none. */
export function useUnsavedGuard(active: boolean) {
  useEffect(() => {
    if (!active) return
    const handler = (e: BeforeUnloadEvent) => { e.preventDefault(); e.returnValue = '' }
    window.addEventListener('beforeunload', handler)
    return () => window.removeEventListener('beforeunload', handler)
  }, [active])
}

// ── Error routing ────────────────────────────────────────────────────────────

/** Tracks one DOM node per field so a failed submit can take the user to the
 *  first thing that's wrong. Keyed by `form_field.field_id` — the same key
 *  `values` and `errors` use. */
export function useFieldAnchors() {
  const refs = useRef<Record<string, HTMLDivElement | null>>({})

  const registerField = (fieldId: string) => (el: HTMLDivElement | null) => {
    refs.current[fieldId] = el
  }

  /** Scroll a field into view and put the cursor in it. Focus goes to the
   *  wrapper's first control rather than the wrapper itself, which makes this
   *  work for every field type — plain inputs, pickers, and file buttons
   *  alike — without `FieldInput` having to forward a ref from each of its
   *  dozen render branches. */
  const focusField = (fieldId: string) => {
    const el = refs.current[fieldId]
    if (!el) return
    el.scrollIntoView({ block: 'center', behavior: 'smooth' })
    const control = el.querySelector<HTMLElement>(
      'input, textarea, select, [contenteditable="true"], button',
    )
    // Give the smooth scroll a moment to start: focusing immediately makes
    // the browser jump straight to the element and the animation never runs.
    window.setTimeout(() => control?.focus({ preventScroll: true }), 120)
  }

  return { registerField, focusField }
}

/** Ctrl/Cmd+Enter and Ctrl/Cmd+S submit, as a React `onKeyDown` handler.
 *
 *  Synthetic rather than a native listener on a ref, deliberately: an embedded
 *  child grid claims Ctrl+S for its own pending rows and stops propagation on
 *  the synthetic event. Only another synthetic handler respects that — a
 *  native listener on an ancestor element fires first and steals the key. */
export function submitHotkeyHandler(onSubmit: () => void) {
  return (e: React.KeyboardEvent) => {
    if (!(e.ctrlKey || e.metaKey)) return
    if (e.key !== 'Enter' && e.key.toLowerCase() !== 's') return
    e.preventDefault()
    onSubmit()
  }
}
