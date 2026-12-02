import { formatDistanceToNow } from 'date-fns'

/**
 * Parse an ISO string as UTC. If the string has no timezone info (naive UTC from backend),
 * append 'Z' so the browser treats it as UTC and converts to local time.
 */
function parseUTC(iso: string): Date {
  if (!iso) return new Date(NaN)
  // Already has timezone info
  if (iso.endsWith('Z') || iso.includes('+') || /[T ]\d\d:\d\d:\d\d-\d/.test(iso)) {
    return new Date(iso)
  }
  return new Date(iso + 'Z')
}

/**
 * Parse a date-only value (`YYYY-MM-DD`, optionally followed by a time we
 * ignore) into a LOCAL Date at midnight — with NO timezone conversion. Use for
 * `date` fields, which represent a calendar date, never a timestamp.
 *
 * The previous behaviour parsed date-only values as UTC midnight and then
 * converted to local time, so any timezone behind UTC rendered the *previous*
 * day (e.g. "2020-09-03" → "Sep 2, 2020"). Reading the Y-M-D parts directly
 * keeps the calendar date intact regardless of the viewer's timezone.
 */
export function parseDateOnly(value: string): Date {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(value ?? '')
  if (!m) return new Date(NaN)
  return new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3]))
}

export function formatDate(iso: string): string {
  const d = parseDateOnly(iso)
  if (isNaN(d.getTime())) return ''
  return d.toLocaleDateString(undefined, { year: 'numeric', month: 'short', day: 'numeric' })
}

export function formatDateTime(iso: string): string {
  const d = parseUTC(iso)
  if (isNaN(d.getTime())) return ''
  return d.toLocaleString(undefined, { year: 'numeric', month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' })
}

export function formatRelative(iso: string): string {
  const d = parseUTC(iso)
  if (isNaN(d.getTime())) return ''
  return formatDistanceToNow(d, { addSuffix: true })
}

/** Format a number as USD currency: 1234.5 → "$1,234.50". Accepts numbers
 *  or numeric strings; returns the original string unchanged for non-numeric
 *  input so partial-typed values during editing don't render as "$NaN". */
export function formatCurrency(value: unknown): string {
  if (value == null || value === '') return ''
  const n = typeof value === 'number' ? value : Number(String(value).replace(/[$,\s]/g, ''))
  if (!Number.isFinite(n)) return String(value)
  return new Intl.NumberFormat(undefined, {
    style: 'currency',
    currency: 'USD',
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  }).format(n)
}

/** Format a number with thousand separators: 1234.5 → "1,234.50". */
export function formatNumber(value: unknown): string {
  if (value == null || value === '') return ''
  const n = typeof value === 'number' ? value : Number(String(value).replace(/[,\s]/g, ''))
  if (!Number.isFinite(n)) return String(value)
  return new Intl.NumberFormat(undefined, { minimumFractionDigits: 0, maximumFractionDigits: 4 }).format(n)
}

/** Format a fractional number as percent: 0.1234 → "12.34%". Treats values
 *  >1 as already in percent (12.34 → "12.34%") so formula authors aren't
 *  forced to remember the convention. */
export function formatPercent(value: unknown): string {
  if (value == null || value === '') return ''
  const n = typeof value === 'number' ? value : Number(String(value).replace(/[%,\s]/g, ''))
  if (!Number.isFinite(n)) return String(value)
  // <=1 → fractional convention, multiply by 100. >1 → already percent.
  const pct = Math.abs(n) <= 1 ? n * 100 : n
  return new Intl.NumberFormat(undefined, { minimumFractionDigits: 0, maximumFractionDigits: 2 }).format(pct) + '%'
}

/** Resolve the effective display type for a field cell. Formula fields can
 *  override their stored value's display via `result_format`; everything
 *  else uses the column's `field_type`. */
export function effectiveDisplayType(field: { field_type: string; result_format?: string | null }): string {
  if (field.field_type === 'formula' && field.result_format) return field.result_format
  return field.field_type
}

const BOOLEAN_TYPES = new Set(['boolean', 'checkbox'])
const NUMERIC_TYPES = new Set(['number', 'integer', 'decimal', 'real', 'double_precision', 'bigint', 'smallint'])

/** Format a raw cell value for read-only display, keyed on its (possibly
 *  overridden) display type. Used by surfaces that render values without an
 *  inline editor — e.g. Reports. Booleans render as a ✓/✗ glyph; date/number
 *  variants delegate to the helpers above; everything else falls back to the
 *  raw string. URL/email link rendering is left to the caller (this returns a
 *  plain string). */
export function formatDisplay(value: unknown, type: string): string {
  if (value == null || value === '') return ''
  if (BOOLEAN_TYPES.has(type)) {
    const truthy = value === true || value === 'true' || value === 't' || value === 1 || value === '1'
    return truthy ? '✓' : '✗'
  }
  if (type === 'date') return formatDate(String(value))
  if (['datetime', 'timestamp', 'timestamptz'].includes(type)) return formatDateTime(String(value))
  if (type === 'currency') return formatCurrency(value)
  if (type === 'percent') return formatPercent(value)
  if (NUMERIC_TYPES.has(type)) return formatNumber(value)
  return String(value)
}

/**
 * Resolve a safe `href` for a user-supplied URL cell value, or `null` if the
 * value can't be made into a safe link (so the caller renders plain text).
 *
 * Only `http(s)` is allowed. A value with no scheme (e.g. `example.com`) is
 * treated as `https://`. Anything with another scheme — notably `javascript:`
 * or `data:` — is rejected, preventing stored-XSS via a clickable link.
 */
export function safeUrlHref(value: unknown): string | null {
  const raw = String(value ?? '').trim()
  if (!raw) return null
  // Scheme-less → assume https. Reject any explicit non-http(s) scheme
  // (javascript:, data:, mailto:, etc. — those aren't safe link targets here).
  const candidate = /^[a-z][a-z0-9+.-]*:/i.test(raw) ? raw : `https://${raw}`
  return /^https?:\/\//i.test(candidate) ? candidate : null
}

export function formatFileSize(bytes: number) {
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`
}

/** Returns the display label for a field — label if set, otherwise the raw name. */
export function fieldLabel(field: { name: string; label?: string | null }): string {
  return field.label?.trim() || field.name
}
