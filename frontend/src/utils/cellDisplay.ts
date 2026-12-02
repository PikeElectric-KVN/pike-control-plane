/** Pure display helpers shared by every table surface (data grid, record
 *  drawer, report tables, published portal). Kept apart from the components in
 *  `components/tables/cellDisplay.tsx` so they can be imported without pulling
 *  React in — the same split as `utils/statusColor.ts` / `ui/status-chip.tsx`.
 */

/** How a column's value is drawn. `auto` (the default when unset) infers the
 *  prettiest sensible rendering from the field type and the value itself;
 *  every other setting is an explicit opt-in or opt-out chosen per column in
 *  the grid builder. `plain` is the escape hatch — it restores bare text. */
export type DisplayStyle = 'auto' | 'plain' | 'chip' | 'avatar' | 'link'

// ── Content sniffing ────────────────────────────────────────────────────────
//
// Field types alone aren't enough. Generated apps overwhelmingly emit `text`
// columns — an app can hold Email / Phone / LinkedIn columns without a single
// field typed `email`/`phone`/`url` — so `auto` looks at the value as well as
// the declared type. Sniffing only ever UPGRADES how a value is drawn; it
// never changes what is stored.

const EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/
// Either an explicit scheme/`www.`, or a bare domain that carries a PATH.
// Requiring the path on bare domains is what keeps `report.pdf` and `3.14`
// from becoming links, while still catching `linkedin.com/in/evamuller` —
// which is how a URL is usually pasted into a generated text column.
const URL_RE = /^(https?:\/\/|www\.)\S+$/i
const BARE_URL_RE = /^[a-z0-9][a-z0-9-]*(\.[a-z0-9-]+)+\/\S*$/i
// Deliberately strict: nothing but phone punctuation, and 7–15 digits (E.164
// caps at 15). A loose pattern turns order numbers and zip codes into dial
// links.
const PHONE_RE = /^[+(]?[\d][\d\s()+./-]{6,}$/
const PHONE_DIGITS_RE = /\d/g
// Dates are the dangerous false positive: `2026-01-01` is eight digits joined
// by hyphens, which is structurally indistinguishable from a phone number.
// Text columns hold dates constantly, so they're excluded by shape first.
const DATE_LIKE_RE = /^\d{4}-\d{1,2}-\d{1,2}|^\d{1,2}[/-]\d{1,2}[/-]\d{2,4}$/

export type TextKind = 'email' | 'url' | 'phone' | null

export function sniffTextKind(raw: string): TextKind {
  const s = raw.trim()
  if (!s || s.length > 200) return null
  if (EMAIL_RE.test(s)) return 'email'
  if (URL_RE.test(s) || BARE_URL_RE.test(s)) return 'url'
  if (!DATE_LIKE_RE.test(s) && PHONE_RE.test(s)) {
    const digits = s.match(PHONE_DIGITS_RE)?.length ?? 0
    if (digits >= 7 && digits <= 15) return 'phone'
  }
  return null
}

/** Strip the noise a URL carries for display: protocol, `www.`, trailing
 *  slash. `https://linkedin.com/in/evamuller` reads as `linkedin.com/in/evamuller`,
 *  which is the part a human actually scans. */
export function shortenUrl(raw: string): string {
  return raw.trim().replace(/^https?:\/\//i, '').replace(/^www\./i, '').replace(/\/+$/, '')
}

/** Up to two initials: "Eva Müller" → EM, "Umbrella Ltd" → UL, "eva" → E. */
export function initialsOf(name: string): string {
  const words = name.trim().split(/\s+/).filter(Boolean)
  if (words.length === 0) return '?'
  if (words.length === 1) return words[0].slice(0, 2).toUpperCase()
  return (words[0][0] + words[words.length - 1][0]).toUpperCase()
}

// ── Column names ────────────────────────────────────────────────────────────

const ACRONYMS = new Set(['id', 'url', 'sql', 'api', 'crm', 'sla', 'pdf', 'nda', 'vat', 'ssn', 'zip'])

/** Turn a raw database column name into something presentable:
 *  `company_id` → `Company`, `first_name` → `First Name`, `linkedInUrl` →
 *  `Linked In URL`.
 *
 *  Only ever used as a LAST resort, after an explicit `display_label` and the
 *  field's own label — so it can't override a name anyone actually chose. It
 *  exists because generated schemas emit snake_case column names and nothing
 *  else fills the gap; the alternative is `company_id` in the header while the
 *  cell underneath reads "Umbrella Ltd".
 *
 *  `stripIdSuffix` is for relation columns, where the trailing `_id` names the
 *  foreign key rather than what the cell shows. It's opt-in because a plain
 *  column legitimately called `external_id` must keep its suffix. */
export function humanizeColumnName(name: string, opts?: { stripIdSuffix?: boolean }): string {
  let s = name.trim()
  if (!s) return name
  if (opts?.stripIdSuffix) {
    const stripped = s.replace(/[_\s-]*id$/i, '')
    // Guard against a column named exactly "id" disappearing entirely.
    if (stripped) s = stripped
  }
  return s
    .replace(/([a-z\d])([A-Z])/g, '$1 $2') // camelCase → camel Case
    .split(/[_\s-]+/)
    .filter(Boolean)
    .map((w) => (ACRONYMS.has(w.toLowerCase()) ? w.toUpperCase() : w[0].toUpperCase() + w.slice(1)))
    .join(' ')
}

/** The one place column headers resolve their text: an explicit override
 *  first, then the field's own label, then a humanized form of the raw name. */
export function resolveColumnLabel(
  field: { name: string; label?: string | null; related_table_id?: string | null },
  override?: { display_label?: string },
): string {
  return (
    override?.display_label
    || field.label
    || humanizeColumnName(field.name, { stripIdSuffix: !!field.related_table_id })
  )
}

// ── Low-cardinality inference ───────────────────────────────────────────────

/** Should a plain text column be drawn as chips?
 *
 *  Only worth it for a small, repeating vocabulary — a Department column, not
 *  a Notes column. The guards matter more than the threshold:
 *
 *   • `rows >= MIN_ROWS` — on a 1-row table EVERY column has exactly one
 *     distinct value, so without this the whole grid turns into chips.
 *   • `distinct < rows / 2` — values must actually REPEAT. A 20-row table with
 *     20 distinct names is not a status column.
 *   • `maxLen` — "Executive" is a category; "Executive sponsor, follow up in
 *     Q3" is prose that happens to be unique so far.
 */
const MIN_ROWS = 8
const MAX_DISTINCT = 12
const MAX_VALUE_LEN = 24

export function looksLowCardinality(values: string[], rowCount: number): boolean {
  if (rowCount < MIN_ROWS) return false
  const distinct = new Set(values.filter((v) => v !== ''))
  if (distinct.size === 0 || distinct.size > MAX_DISTINCT) return false
  if (distinct.size >= rowCount / 2) return false
  for (const v of distinct) if (v.length > MAX_VALUE_LEN) return false
  return true
}
