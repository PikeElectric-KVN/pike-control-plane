import { createContext } from 'react'
import type { CustomPageContent } from '@/types'
import type { SnapshotForm, SnapshotReport } from '@/api/publishing'

// Contexts that carry the frozen published-app snapshot down to the inline
// widgets. Extracted from DashboardViewPage.tsx so that file only exports
// components (keeps Fast Refresh working). The Published Portal provides these;
// when absent, the inline widgets fall back to fetching live data.

/**
 * Frozen section content from the published app snapshot, keyed by section id.
 * The Published Portal provides this so embedded sections render the version
 * captured at app-publish time — NOT the author's live draft. When this context
 * is absent (authoring page builder / view), InlineSectionWidget falls back to
 * fetching the section live.
 */
export const PublishedSectionsContext = createContext<Record<string, CustomPageContent | null> | null>(null)

/** Frozen form+fields from the published snapshot, keyed by form id. Portal-only. */
export const PublishedFormsContext = createContext<Record<string, SnapshotForm> | null>(null)

/** Frozen report config from the published snapshot, keyed by report id. Portal-only. */
export const PublishedReportsContext = createContext<Record<string, SnapshotReport> | null>(null)

/**
 * The host's own page-navigation handlers, for custom-page frames embedded in a
 * widget (`InlineSectionWidget`).
 *
 * A `CustomPageFrame` given no `onNavigatePage` falls back to routing
 * `Pike.navigate()` at the AUTHENTICATED builder URL
 * (`/orgs/:orgId/apps/:appId/pages/:id/view`). That is correct in the designer,
 * but in the Published Portal it throws the viewer out of `/published/...` and
 * into the builder — so a section's drill-down has to be routed by the portal
 * instead. The portal renders its widgets through `WidgetCard`, which is shared
 * with the designer and has many call sites, so this rides a context rather than
 * being drilled through as props.
 *
 * Absent (designer / page builder) the frame keeps its built-in fallback, which
 * is what those hosts want.
 */
export interface PortalNav {
  onNavigatePage: (pageId: string, params?: Record<string, unknown> | null) => void
  onListPages: () => Array<{ id: string; name: string }>
  onBack: () => void
  canGoBack: boolean
}
export const PortalNavContext = createContext<PortalNav | null>(null)
