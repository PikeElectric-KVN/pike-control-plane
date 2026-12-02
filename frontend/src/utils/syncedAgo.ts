/** "synced 2m ago" for a naive-UTC ISO timestamp from the API. */
export function syncedAgo(iso: string | null): string {
  if (!iso) return 'not synced yet'
  const s = Math.max(0, (Date.now() - new Date(iso.endsWith('Z') ? iso : `${iso}Z`).getTime()) / 1000)
  if (s < 60) return 'synced just now'
  if (s < 3600) return `synced ${Math.round(s / 60)}m ago`
  if (s < 86400) return `synced ${Math.round(s / 3600)}h ago`
  return `synced ${Math.round(s / 86400)}d ago`
}
