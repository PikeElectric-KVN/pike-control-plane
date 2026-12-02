import { format, isValid, parse } from 'date-fns'

/**
 * Typed-text date parsing for inline grid editors. Everything here works in
 * LOCAL time on purpose: `date` columns are calendar dates and `datetime`
 * columns are stored as naive ISO strings, so round-tripping through a Date
 * must never apply a timezone conversion (`new Date('YYYY-MM-DD')` parses as
 * UTC midnight and shifts a day for viewers behind UTC — see parseDateOnly in
 * formatters.ts for the display-side fix).
 */

const DATE_FORMATS = ['yyyy-MM-dd', 'M/d/yyyy', 'M-d-yyyy', 'MMM d, yyyy']
const TIME_FORMATS = ['H:mm', 'h:mm a', 'H:mm:ss']

function tryFormats(text: string, formats: string[]): Date | null {
  for (const f of formats) {
    const d = parse(text, f, new Date())
    if (isValid(d)) return d
  }
  return null
}

/** Parse user-typed text as a calendar date (local). Returns null when the
 *  text doesn't match any accepted format. */
export function parseDateText(text: string): Date | null {
  const t = text.trim()
  if (!t) return null
  return tryFormats(t, DATE_FORMATS)
}

/** Parse user-typed text as a date + optional time (local). A missing time
 *  means midnight. Also accepts the stored naive-ISO shape
 *  (`yyyy-MM-dd'T'HH:mm[:ss]`) so an unedited stored value round-trips. */
export function parseDateTimeText(text: string): Date | null {
  const t = text.trim().replace(/\s+/g, ' ')
  if (!t) return null
  const iso = tryFormats(t, ["yyyy-MM-dd'T'HH:mm:ss", "yyyy-MM-dd'T'HH:mm"])
  if (iso) return iso
  for (const df of DATE_FORMATS) {
    const d = tryFormats(t, TIME_FORMATS.map((tf) => `${df} ${tf}`))
    if (d) return d
  }
  return tryFormats(t, DATE_FORMATS)
}

/** Local Date → stored `date` value (`yyyy-MM-dd`). */
export function toIsoDate(d: Date): string {
  return format(d, 'yyyy-MM-dd')
}

/** Local Date → the text shown in editors (`MM-dd-yyyy`, US-friendly).
 *  Presentation only — commits always normalise back to the ISO shape. */
export function toEditDate(d: Date): string {
  return format(d, 'MM-dd-yyyy')
}

/** Local Date → stored naive `datetime` value (`yyyy-MM-dd'T'HH:mm:ss`, no tz). */
export function toIsoDateTime(d: Date): string {
  return format(d, "yyyy-MM-dd'T'HH:mm:ss")
}

/** Stored `date` value → text shown in the editor (`MM-dd-yyyy`). Unparseable
 *  non-empty values pass through unchanged so the user can see and fix them. */
export function editTextForDate(stored: unknown): string {
  const s = stored == null ? '' : String(stored)
  if (!s) return ''
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(s)
  if (m) return `${m[2]}-${m[3]}-${m[1]}`
  const d = parseDateText(s)
  return d ? toEditDate(d) : s
}

/** Stored `datetime` value → text shown in the editor (`MM-dd-yyyy HH:mm`,
 *  keeping seconds only when non-zero so an unedited value commits back
 *  byte-identical). Unparseable non-empty values pass through unchanged. */
export function editTextForDateTime(stored: unknown): string {
  const s = stored == null ? '' : String(stored)
  if (!s) return ''
  const d = parseDateTimeText(s)
  if (!d) return s
  return format(d, d.getSeconds() ? 'MM-dd-yyyy HH:mm:ss' : 'MM-dd-yyyy HH:mm')
}
