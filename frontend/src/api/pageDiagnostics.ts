import { apiClient } from './client'

/**
 * Runtime errors reported by an AI-built page running in the sandbox.
 *
 * The frame is null-origin and cannot call the API itself, so `CustomPageFrame`
 * receives the page's failures over postMessage and forwards them here. The
 * backend holds them briefly and pastes them into the next refine prompt, which
 * is the only way the generator ever learns what its code actually did.
 *
 * Best-effort by design: this fires while the user is already dealing with a
 * broken page, so a failed report must never surface as a second error.
 */
export interface PageDiagnosticEntry {
  level: 'error' | 'warn'
  message: string
  source?: string
}

export const pageDiagnosticsApi = {
  report: (appId: string, targetId: string, entries: PageDiagnosticEntry[]) =>
    apiClient
      .post<{ accepted: number }>(`/apps/${appId}/page-diagnostics`, {
        target_id: targetId,
        entries,
      })
      .then((r) => r.data)
      .catch(() => ({ accepted: 0 })),
}
