import { create } from 'zustand'
import type { App, FilterChainEntry } from '@/types'

interface AppState {
  currentApp: App | null
  setCurrentApp: (app: App | null) => void
  /** The app an org-level screen (Tables, DB Designer) acts as when there is no
   *  current app — the one whose role grants it table access. Sent as
   *  X-Pike-App-Id only while `currentApp` is null. */
  actingAppId: string | null
  setActingAppId: (id: string | null) => void
  lastOrgId: string | null
  setLastOrgId: (id: string | null) => void
  sidebarCollapsed: boolean
  toggleSidebar: () => void
  // Global hierarchical filters: tableId → selected record IDs (multi-select)
  globalFilters: Record<string, string[]>
  setGlobalFilter: (tableId: string, ids: string[]) => void
  clearGlobalFilters: () => void
}

export const useAppStore = create<AppState>()((set, get) => ({
  currentApp: null,
  setCurrentApp: (app) => set({ currentApp: app }),
  actingAppId: null,
  setActingAppId: (id) => set({ actingAppId: id }),
  lastOrgId: null,
  setLastOrgId: (id) => set({ lastOrgId: id }),
  // Start collapsed (icon rail) on load; the rail expands on hover and the
  // ☰ toggle pins it open.
  sidebarCollapsed: true,
  toggleSidebar: () => set((s) => ({ sidebarCollapsed: !s.sidebarCollapsed })),

  globalFilters: {},

  setGlobalFilter: (tableId, ids) => set((s) => {
    const chain: FilterChainEntry[] = s.currentApp?.config?.filter_chain ?? []
    const idx = chain.findIndex((e) => e.table_id === tableId)
    // Clear downstream levels
    const downstream = chain.slice(idx + 1).map((e) => e.table_id)
    const newFilters: Record<string, string[]> = { ...s.globalFilters }
    if (ids.length === 0) {
      delete newFilters[tableId]
    } else {
      newFilters[tableId] = ids
    }
    downstream.forEach((id) => delete newFilters[id])
    return { globalFilters: newFilters }
  }),

  clearGlobalFilters: () => set({ globalFilters: {} }),
}))
