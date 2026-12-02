import type { Field } from '@/types'
import { parseDateOnly } from '@/utils/formatters'

/**
 * Display helpers shared by the record panel's tabs. They live here rather than
 * in the panel because the activity feed renders the same values the details
 * tab does — a history entry that says `Due: 2026-01-04T00:00:00Z` instead of
 * `January 4, 2026` is the raw-JSON problem in a different shape.
 */

export function formatFieldValue(val: unknown, field: Field): string {
  if (val === null || val === undefined || val === '') return '—'
  if (field.field_type === 'boolean') return val ? 'Yes' : 'No'
  if ((field.field_type === 'date' || field.field_type === 'datetime') && val) {
    // `date` is a calendar date — parse the Y-M-D parts directly so it is NOT
    // shifted a day by timezone conversion (a UTC-midnight date would otherwise
    // render the previous day in timezones behind UTC). `datetime` is a real
    // timestamp, so it keeps the normal local conversion.
    if (field.field_type === 'date') {
      const d = parseDateOnly(String(val))
      if (!isNaN(d.getTime())) {
        return d.toLocaleDateString(undefined, { month: 'long', day: 'numeric', year: 'numeric' })
      }
    } else {
      const d = new Date(String(val))
      if (!isNaN(d.getTime())) return d.toLocaleString()
    }
  }
  return String(val)
}

export function timeAgo(dateStr: string): string {
  const diff = Date.now() - new Date(dateStr).getTime()
  const mins = Math.floor(diff / 60000)
  if (mins < 1) return 'just now'
  if (mins < 60) return `${mins}m ago`
  const hrs = Math.floor(mins / 60)
  if (hrs < 24) return `${hrs}h ago`
  const days = Math.floor(hrs / 24)
  return `${days}d ago`
}

/** `Today` / `Yesterday` / a date, for the activity feed's day separators. */
export function dayLabel(dateStr: string): string {
  const d = new Date(dateStr)
  const today = new Date()
  const startOf = (x: Date) => new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime()
  const delta = Math.round((startOf(today) - startOf(d)) / 86_400_000)
  if (delta === 0) return 'Today'
  if (delta === 1) return 'Yesterday'
  return d.toLocaleDateString(undefined, { month: 'short', day: 'numeric', year: 'numeric' })
}
