import { createContext, useContext } from 'react'

/**
 * Supplies the current app id to attachment cells so they can upload to / resolve
 * from blob storage without prop-drilling through every grid/form/drawer level.
 * Wrap each surface that renders file/SVG cells (TablePage, FormEntryPage,
 * RecordDetailDrawer, DashboardViewPage, PublishedPortal). When absent, cells
 * fall back to embedded behavior.
 */
const AttachmentAppContext = createContext<string | undefined>(undefined)

export const AttachmentAppProvider = AttachmentAppContext.Provider

export function useAttachmentAppId(): string | undefined {
  return useContext(AttachmentAppContext)
}
