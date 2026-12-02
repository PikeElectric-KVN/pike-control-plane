// Helpers for Pike.navigate() page params — the small JSON object a custom
// page hands to its destination page. Params travel in the URL as
// `?pp=<encodeURIComponent(JSON.stringify(params))>` so deep links and browser
// back/forward keep working; the destination page reads them synchronously via
// Pike.params() (backed by window.__pikeParams injected into the srcDoc).

/** Serialized-size cap for navigation params — they live in the URL. */
export const PIKE_PARAMS_MAX_CHARS = 2000

/**
 * Parse a raw `?pp=` query value into a params object.
 * Malformed JSON or a non-plain-object payload (the URL is user-editable)
 * yields null so the destination page just sees Pike.params() === {}.
 */
export function parsePikeParams(raw: string | null | undefined): Record<string, unknown> | null {
  if (!raw) return null
  try {
    const parsed: unknown = JSON.parse(raw)
    if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) {
      return parsed as Record<string, unknown>
    }
  } catch { /* malformed pp → no params */ }
  return null
}

/** Build the `?pp=` query-string suffix for a navigation ('' when no params). */
export function encodePikeParams(params: Record<string, unknown> | null | undefined): string {
  if (!params) return ''
  return `?pp=${encodeURIComponent(JSON.stringify(params))}`
}
