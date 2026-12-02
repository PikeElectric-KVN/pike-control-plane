/**
 * Default-value token resolver — frontend mirror of backend/app/core/tokens.py.
 * Keep the token table in sync with the backend.
 *
 * Tokens (case-insensitive, whitespace inside the braces ignored):
 *   {{today}}                 current local date (YYYY-MM-DD)
 *   {{now}}                   current datetime (ISO)
 *   {{uuid}}                  a new UUID v4
 *   {{current_user}}          logged-in user's id
 *       aliases: current_user.id, current_user_id, user_id
 *   {{current_user.name}}     logged-in user's full name (falls back to email)
 *       aliases: current_user.full_name, current_user_name, user_name
 *   {{current_user.email}}    logged-in user's email
 *       aliases: current_user_email, user_email
 *   {{record.<column>}}       a value from the record being created
 *
 * The browser pre-fill is a preview: the server applies the same defaults on
 * insert, so a value the browser couldn't resolve still lands correctly.
 */

const TOKEN_RE = /\{\{\s*([A-Za-z_][\w.]*)\s*\}\}/g
const WHOLE_TOKEN_RE = /^\{\{\s*([A-Za-z_][\w.]*)\s*\}\}$/

const USER_ID = new Set(['current_user', 'current_user.id', 'current_user_id', 'user_id'])
const USER_NAME = new Set(['current_user.name', 'current_user.full_name', 'current_user_name', 'user_name'])
const USER_EMAIL = new Set(['current_user.email', 'current_user_email', 'user_email'])
const SIMPLE = new Set(['today', 'now', 'uuid'])

/** Canonical spellings, in the order the UI should offer them. */
export const KNOWN_TOKENS: Array<{ token: string; label: string }> = [
  { token: '{{current_user}}', label: 'Logged-in user' },
  { token: '{{current_user.name}}', label: 'User name' },
  { token: '{{current_user.email}}', label: 'User email' },
  { token: '{{today}}', label: 'Today' },
  { token: '{{now}}', label: 'Now' },
  { token: '{{uuid}}', label: 'New ID' },
]

export interface CurrentUserLike {
  id?: string | null
  email?: string | null
  full_name?: string | null
}

export interface ResolveOpts {
  /** The logged-in user (preferred — enables name/email tokens). */
  currentUser?: CurrentUserLike | null
  /** Legacy: just the user id. */
  currentUserId?: string | null
  /** Values of the record being created, keyed by column name. */
  record?: Record<string, unknown> | null
}

function uuidv4(): string {
  // Prefer crypto.randomUUID where available (modern browsers, Node 18+).
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return crypto.randomUUID()
  }
  // Fallback uses the CSPRNG via getRandomValues — NOT Math.random — so the
  // resulting UUIDs don't leak the predictable Math.random state if this
  // path is exercised. CodeQL's js/insecure-randomness rule flags any
  // Math.random in id-generation paths, and the analyzer can't tell that
  // these UUIDs aren't security material, so we just use a proper RNG.
  if (typeof crypto !== 'undefined' && typeof crypto.getRandomValues === 'function') {
    const bytes = new Uint8Array(16)
    crypto.getRandomValues(bytes)
    bytes[6] = (bytes[6] & 0x0f) | 0x40 // version 4
    bytes[8] = (bytes[8] & 0x3f) | 0x80 // variant 10
    const hex = Array.from(bytes, (b) => b.toString(16).padStart(2, '0')).join('')
    return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`
  }
  // Last-resort placeholder: only reachable if the runtime exposes no Web
  // Crypto at all. Returning a constant string is intentional — it forces a
  // visible breakage (duplicate UUIDs) rather than silently issuing
  // predictable IDs from Math.random.
  return '00000000-0000-4000-8000-000000000000'
}

/** Local calendar date — `toISOString()` is UTC and shows tomorrow's date for
 *  US users in the evening. */
function localToday(): string {
  const d = new Date()
  const mm = String(d.getMonth() + 1).padStart(2, '0')
  const dd = String(d.getDate()).padStart(2, '0')
  return `${d.getFullYear()}-${mm}-${dd}`
}

export function isKnownToken(raw: string): boolean {
  const t = raw.trim().toLowerCase()
  if (SIMPLE.has(t) || USER_ID.has(t) || USER_NAME.has(t) || USER_EMAIL.has(t)) return true
  return t.startsWith('record.') && t.length > 'record.'.length
}

/** The `{{...}}` spellings in `template` the server will reject. */
export function findUnknownTokens(template: string | null | undefined): string[] {
  if (!template) return []
  const out: string[] = []
  for (const m of String(template).matchAll(TOKEN_RE)) {
    if (!isKnownToken(m[1])) out.push(m[0])
  }
  return out
}

function resolveOne(token: string, opts: ResolveOpts): string | null {
  const t = token.trim().toLowerCase()
  const user = opts.currentUser ?? (opts.currentUserId ? { id: opts.currentUserId } : null)
  if (t === 'today') return localToday()
  if (t === 'now') return new Date().toISOString()
  if (t === 'uuid') return uuidv4()
  if (USER_ID.has(t)) return user?.id ?? null
  if (USER_NAME.has(t)) return (user?.full_name || '').trim() || user?.email || null
  if (USER_EMAIL.has(t)) return user?.email ?? null
  if (t.startsWith('record.')) {
    const col = t.slice('record.'.length)
    const rec = opts.record ?? {}
    const hit = Object.entries(rec).find(([k]) => k.toLowerCase() === col)
    return hit && hit[1] != null ? String(hit[1]) : null
  }
  throw new Error('unknown token')
}

/**
 * Resolve a stored default to the value to pre-fill. Returns null when there is
 * nothing to fill — including a single token that can't resolve yet (e.g.
 * `{{current_user}}` before /users/me has loaded), so callers can retry later
 * instead of writing an empty string.
 */
export function resolveDefaultValue(
  raw: string | null | undefined,
  opts: ResolveOpts = {},
): string | null {
  if (raw == null) return null
  const s = String(raw).trim()
  if (!s) return null
  const whole = s.match(WHOLE_TOKEN_RE)
  if (whole) {
    try {
      const v = resolveOne(whole[1], opts)
      return v == null || v === '' ? null : v
    } catch {
      return s
    }
  }
  return s.replace(TOKEN_RE, (match, token: string) => {
    try {
      return resolveOne(token, opts) ?? ''
    } catch {
      return match
    }
  })
}
