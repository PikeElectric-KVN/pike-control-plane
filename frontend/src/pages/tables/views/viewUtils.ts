// ── Shared utilities for table views ─────────────────────────────────────────

/** Stable hue from a string — same string always yields same color */
export function stringToColor(s: string): string {
  let hash = 0
  for (let i = 0; i < s.length; i++) hash = s.charCodeAt(i) + ((hash << 5) - hash)
  const hue = Math.abs(hash) % 360
  return `hsl(${hue}, 55%, 55%)`
}

/** Stable bg/text pair for badges */
// Hues for values whose words carry a meaning, so a status reads right with no
// setup: a hashed colour made "Success" red and "Failed" green by chance.
const GREEN = 142, RED = 0, AMBER = 38, BLUE = 212, NEUTRAL = -1
const STATUS_EXACT: Record<string, number> = {
  'not started': NEUTRAL, 'not approved': RED, 'not paid': RED, 'in progress': AMBER,
  'on hold': AMBER, 'n/a': NEUTRAL, 'yes': GREEN, 'no': NEUTRAL, 'true': GREEN, 'false': NEUTRAL,
  'high': RED, 'urgent': RED, 'critical': RED, 'medium': AMBER, 'low': NEUTRAL,
}
// Checked in order; the first group with a matching word wins, so
// "Approval failed" is red and "Awaiting approval" amber.
const STATUS_WORDS: [number, string[]][] = [
  [RED, ['fail', 'failed', 'failure', 'error', 'errored', 'reject', 'rejected', 'denied', 'declined',
         'cancel', 'cancelled', 'canceled', 'overdue', 'blocked', 'expired', 'invalid', 'lost', 'void',
         'breach', 'breached', 'late', 'missed', 'bounced', 'terminated']],
  [AMBER, ['pending', 'waiting', 'awaiting', 'submitted', 'review', 'reviewing', 'hold', 'partial',
           'partially', 'warning', 'queued', 'processing', 'running', 'progress', 'requested', 'escalated']],
  [GREEN, ['success', 'succeeded', 'successful', 'complete', 'completed', 'done', 'approved', 'active',
           'paid', 'passed', 'pass', 'resolved', 'closed', 'delivered', 'fulfilled', 'processed', 'ok',
           'valid', 'enabled', 'won', 'accepted', 'confirmed', 'shipped', 'received', 'available', 'healthy']],
  [BLUE, ['new', 'open', 'scheduled', 'planned', 'assigned', 'started', 'info', 'ready', 'issued']],
  [NEUTRAL, ['draft', 'inactive', 'archived', 'unknown', 'none', 'disabled', 'skipped', 'stopped',
             'deferred', 'retired']],
]

/** The meaning hue of a status-like value ("Completed" → green), or null when
 *  its words carry none. NEUTRAL (-1) means grey. */
export function statusHue(value: string): number | null {
  const v = value.trim().toLowerCase().replace(/[_-]+/g, ' ').replace(/\s+/g, ' ')
  if (!v || v.length > 40) return null
  if (v in STATUS_EXACT) return STATUS_EXACT[v]
  const words = v.split(/[^a-z/]+/).filter(Boolean)
  for (const [hue, list] of STATUS_WORDS) {
    if (words.some((w) => list.includes(w))) return hue
  }
  return null
}

export function stringToBadgeStyle(s: string): { background: string; color: string } {
  const meaning = statusHue(s)
  if (meaning === NEUTRAL) return { background: 'hsl(220, 8%, 22%)', color: 'hsl(220, 10%, 78%)' }
  let hue: number
  if (meaning != null) {
    hue = meaning
  } else {
    let hash = 0
    for (let i = 0; i < s.length; i++) hash = s.charCodeAt(i) + ((hash << 5) - hash)
    hue = Math.abs(hash) % 360
  }
  return {
    background: `hsl(${hue}, 40%, 20%)`,
    color: `hsl(${hue}, 70%, 75%)`,
  }
}

/** Parse a date/datetime value to a JS Date, or null */
export function parseDate(val: unknown): Date | null {
  if (!val) return null
  const d = new Date(String(val))
  return isNaN(d.getTime()) ? null : d
}

/** Is the date value strictly in the past (before today at midnight)? */
export function isOverdue(val: unknown): boolean {
  const d = parseDate(val)
  if (!d) return false
  const today = new Date(); today.setHours(0, 0, 0, 0)
  return d < today
}

/** Is the date value today? */
export function isToday(val: unknown): boolean {
  const d = parseDate(val)
  if (!d) return false
  const today = new Date()
  return (
    d.getFullYear() === today.getFullYear() &&
    d.getMonth() === today.getMonth() &&
    d.getDate() === today.getDate()
  )
}

/** Is the date value within the next 7 days (exclusive of today)? */
export function isDueThisWeek(val: unknown): boolean {
  const d = parseDate(val)
  if (!d) return false
  const today = new Date(); today.setHours(0, 0, 0, 0)
  const week = new Date(today); week.setDate(week.getDate() + 7)
  return d >= today && d < week
}

/** Format a date/datetime value for compact display (e.g. "Mar 22") */
export function fmtDate(val: unknown): string {
  const d = parseDate(val)
  if (!d) return ''
  return d.toLocaleDateString(undefined, { month: 'short', day: 'numeric' })
}

/** Format as "Mar 22, 2026" */
export function fmtDateLong(val: unknown): string {
  const d = parseDate(val)
  if (!d) return ''
  return d.toLocaleDateString(undefined, { month: 'short', day: 'numeric', year: 'numeric' })
}

/** Is a status value considered "done"? */
export function isDoneStatus(val: unknown): boolean {
  if (!val) return false
  const s = String(val).toLowerCase()
  return ['done', 'complete', 'completed', 'closed', 'finished', 'resolved', 'cancelled', 'canceled'].some(t => s.includes(t))
}

/** Initials from a name string (up to 2 chars) */
export function initials(name: string): string {
  return name
    .split(/\s+/)
    .filter(Boolean)
    .slice(0, 2)
    .map(w => w[0].toUpperCase())
    .join('')
}

/** Priority color classes */
export function priorityColor(val: unknown): string {
  const s = String(val ?? '').toLowerCase()
  if (s.includes('high') || s.includes('urgent') || s.includes('critical')) return 'text-danger bg-danger/10'
  if (s.includes('med')) return 'text-warning bg-warning/10'
  if (s.includes('low')) return 'text-muted-foreground bg-muted/30'
  return 'text-muted-foreground bg-muted/30'
}
