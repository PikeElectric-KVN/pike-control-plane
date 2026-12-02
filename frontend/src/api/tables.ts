import { apiClient } from './client'
import type {
  Table, TableRecord, OrgTable,
  DataModelStatus, DataModelVersion, DataModelImportPlan, DataModelImportResult,
} from '@/types'
import type { PaginatedResponse } from './client'
import type { ColumnFilter } from '@/types/savedView'

export interface RecordChildLink {
  table_id: string
  table_name: string
  display_name: string
  fk_column: string
  field_id: string
  label: string
  count: number
}

export interface TableStats {
  physical_name: string
  available: boolean
  reason?: string
  row_count?: number
  row_count_estimate?: number
  size?: {
    total_bytes: number
    heap_bytes: number
    indexes_bytes: number
    toast_bytes: number
  }
  bloat?: {
    live_tuples: number
    dead_tuples: number
    dead_pct: number
  }
  vacuum?: {
    last_vacuum: string | null
    last_autovacuum: string | null
    last_analyze: string | null
    last_autoanalyze: string | null
  }
  scans?: {
    sequential: number
    index: number
    index_use_pct: number | null
  }
  index_count?: number
  health?: 'good' | 'warning' | 'attention'
  warnings?: string[]
}

export type OrgTableAction = 'view' | 'create' | 'edit' | 'delete' | 'export'

export interface OrgTableAccess {
  org_id: string
  /** The app whose role grants each action; null when none does. */
  apps: Record<OrgTableAction, string | null>
  can: Record<OrgTableAction, boolean>
}

export const tablesApi = {
  /** Every table in this app's org, sorted by name. Tables have no owning app,
   *  so there is nothing here the app can't use. */
  list: (_orgId: string, appId: string) =>
    apiClient
      .get<PaginatedResponse<Table>>(`/apps/${appId}/tables`)
      .then((r) => r.data.items),

  /** The org's Tables screen: every table in the org, as whichever of the
   *  caller's apps grants table:view. */
  listOrg: (orgId: string) =>
    apiClient
      .get<PaginatedResponse<Table>>(`/orgs/${orgId}/tables/with-fields`, { params: { limit: 500 } })
      .then((r) => r.data.items),

  get: (_orgId: string, tableId: string) =>
    apiClient.get<Table>(`/tables/${tableId}`).then((r) => r.data),

  create: (_orgId: string, appId: string, data: { name: string; description?: string }) =>
    apiClient.post<Table>(`/apps/${appId}/tables`, data).then((r) => r.data),

  createOrg: (orgId: string, data: { name: string; description?: string }) =>
    apiClient.post<Table>(`/orgs/${orgId}/tables`, data).then((r) => r.data),

  /** What the caller may do on the org's Tables / DB Designer screens, and the
   *  app each action is carried out as (roles live on apps). */
  orgAccess: (orgId: string) =>
    apiClient.get<OrgTableAccess>(`/orgs/${orgId}/table-access`).then((r) => r.data),

  update: (_orgId: string, tableId: string, data: { name?: string; display_name?: string | null; description?: string; display_field?: string }) =>
    apiClient.patch<Table>(`/tables/${tableId}`, data).then((r) => r.data),

  delete: (_orgId: string, tableId: string) =>
    apiClient.delete(`/tables/${tableId}`).then((r) => r.data),

  /** Postgres-native health stats for a table (row count, size breakdown,
   *  bloat, last vacuum/analyze, scan stats). See backend route docstring. */
  getStats: (tableId: string) =>
    apiClient.get<TableStats>(`/tables/${tableId}/stats`).then((r) => r.data),

  listRecords: (_orgId: string, tableId: string, params?: {
    page?: number; page_size?: number
    filter_col?: string; filter_val?: string
    search?: string
    /** Columns `search` matches (any type). Default: every text column. */
    search_fields?: string[]
    sort_col?: string; sort_dir?: 'asc' | 'desc'
    scope_chain?: Array<{ col: string; in_table?: string; match_ids?: string[] }>
    lookupMatches?: Array<{ col: string; values: string[] }>
    /** Type-aware column conditions, ANDed server-side. Unlike the single
     *  `filter_col`/`filter_val` pair these support several columns at once
     *  plus ranges and multi-select IN lists. */
    filters?: ColumnFilter[]
  }) => {
    const offset = params?.page ? (params.page - 1) * (params.page_size ?? 25) : 0
    const limit = params?.page_size ?? 25
    return apiClient
      .get<PaginatedResponse<TableRecord>>(`/tables/${tableId}/records`, {
        params: {
          offset, limit,
          filter_col: params?.filter_col,
          filter_val: params?.filter_val,
          search: params?.search,
          search_fields: params?.search_fields?.length ? params.search_fields.join(',') : undefined,
          sort_col: params?.sort_col,
          sort_dir: params?.sort_dir,
          scope_chain: params?.scope_chain ? JSON.stringify(params.scope_chain) : undefined,
          lookup_matches: params?.lookupMatches?.length ? JSON.stringify(params.lookupMatches) : undefined,
          filters: params?.filters?.length ? JSON.stringify(params.filters) : undefined,
        },
      })
      .then((r) => r.data)
  },

  createRecord: (_orgId: string, tableId: string, data: Record<string, unknown>) =>
    apiClient.post<TableRecord>(`/tables/${tableId}/records`, data).then((r) => r.data),

  updateRecord: (_orgId: string, tableId: string, recordId: string, data: Record<string, unknown>) =>
    apiClient.patch<TableRecord>(`/tables/${tableId}/records/${recordId}`, data).then((r) => r.data),

  deleteRecord: (_orgId: string, tableId: string, recordId: string) =>
    apiClient.delete(`/tables/${tableId}/records/${recordId}`).then((r) => r.data),

  getRecord: (_orgId: string, tableId: string, recordId: string) =>
    apiClient.get<TableRecord>(`/tables/${tableId}/records/${recordId}`).then((r) => r.data),

  /** Names for a batch of records — {id: label} by `field` or the table's
   *  title column. Prefer `loadRecordLabel` (batches per tick). */
  recordLabels: (tableId: string, ids: string[], field?: string | null) =>
    apiClient
      .get<Record<string, string>>(`/tables/${tableId}/records/labels`, {
        params: { ids: ids.join(','), ...(field ? { field } : {}) },
      })
      .then((r) => r.data),

  /** Child lists for a record page: every column in the org that links to
   *  this table, with how many rows point at the record. */
  recordChildren: (tableId: string, recordId: string) =>
    apiClient.get<RecordChildLink[]>(`/tables/${tableId}/records/${recordId}/children`).then((r) => r.data),

  bulkCreateRecords: (_orgId: string, tableId: string, data: Record<string, unknown>[], upsertKey?: string | null) =>
    apiClient.post<Record<string, unknown>[]>(
      `/tables/${tableId}/records/bulk`,
      data,
      upsertKey ? { params: { upsert_key: upsertKey } } : undefined,
    ).then((r) => r.data),

  exportExcel: (_orgId: string, tableId: string, columns?: string[]) =>
    apiClient
      .get(`/tables/${tableId}/records/export-excel`, {
        responseType: 'blob',
        // Restrict the export to the grid's visible columns (PITAI-302).
        params: columns && columns.length ? { columns: columns.join(',') } : undefined,
      })
      .then((r) => r.data as Blob),

  importExcel: (_orgId: string, tableId: string, file: File, uniqueFields: string[]) => {
    const fd = new FormData()
    fd.append('file', file)
    fd.append('unique_fields', JSON.stringify(uniqueFields))
    return apiClient
      .post<{ created: number; updated: number }>(`/tables/${tableId}/records/import-excel`, fd, {
        headers: { 'Content-Type': undefined },  // let axios set multipart/form-data + boundary
      })
      .then((r) => r.data)
  },

  exportCsv: (_orgId: string, tableId: string) =>
    apiClient
      .get(`/tables/${tableId}/records/export-csv`, { responseType: 'blob' })
      .then((r) => r.data as Blob),

  importCsv: (_orgId: string, tableId: string, file: File, uniqueFields: string[]) => {
    const fd = new FormData()
    fd.append('file', file)
    fd.append('unique_fields', JSON.stringify(uniqueFields))
    return apiClient
      .post<{ created: number; updated: number }>(`/tables/${tableId}/records/import-csv`, fd, {
        headers: { 'Content-Type': undefined },
      })
      .then((r) => r.data)
  },

  listAllRecords: (_orgId: string, tableId: string, limit = 500) =>
    apiClient
      .get<{ items: Record<string, unknown>[]; total: number }>(`/tables/${tableId}/records`, { params: { offset: 0, limit } })
      .then((r) => r.data.items),

  /** Rows whose updated_at is strictly after `since` (ISO-8601) — the changed
   *  rows for an incremental/offline sync. Same shape as listAllRecords. */
  listRecordsUpdatedSince: (_orgId: string, tableId: string, since: string, limit = 2000) =>
    apiClient
      .get<{ items: Record<string, unknown>[]; total: number }>(`/tables/${tableId}/records`, {
        params: { offset: 0, limit, updated_since: since },
      })
      .then((r) => r.data.items),

  /**
   * Fetch EVERY record of a table by paginating the records endpoint (which
   * caps each request at 2000 rows). Loops offset by `pageSize` until the
   * server's reported `total` is reached (or a short page signals the end).
   * Optional `updatedSince` narrows to changed rows for an incremental sync.
   *
   * `maxRows` is a safety ceiling to avoid unbounded memory on a runaway table;
   * pass Infinity for truly all rows. `onPage` reports cumulative progress.
   */
  listEveryRecord: async (
    _orgId: string,
    tableId: string,
    opts: {
      pageSize?: number
      updatedSince?: string
      maxRows?: number
      onPage?: (fetched: number, total: number) => void
    } = {},
  ): Promise<Record<string, unknown>[]> => {
    const pageSize = Math.min(opts.pageSize ?? 2000, 2000) // backend hard cap
    const maxRows = opts.maxRows ?? Infinity
    const all: Record<string, unknown>[] = []
    let offset = 0
    // Loop until we've pulled `total` rows, a page comes back short (last page),
    // or we hit the safety ceiling.
    for (;;) {
      const { data } = await apiClient.get<{ items: Record<string, unknown>[]; total: number }>(
        `/tables/${tableId}/records`,
        {
          params: {
            offset,
            limit: pageSize,
            ...(opts.updatedSince ? { updated_since: opts.updatedSince } : {}),
          },
        },
      )
      const items = data.items ?? []
      all.push(...items)
      opts.onPage?.(all.length, data.total ?? all.length)
      offset += items.length
      const done =
        items.length < pageSize ||        // last (short) page
        offset >= (data.total ?? 0) ||    // reached server total
        all.length >= maxRows ||          // safety ceiling
        items.length === 0                // defensive: never loop forever
      if (done) break
    }
    return all.length > maxRows ? all.slice(0, maxRows) : all
  },

  /** Record ids deleted from this table since `since` (ISO-8601), for pruning
   *  the offline corpus. Omit `since` for all known deletions. */
  listTombstones: (_orgId: string, tableId: string, since?: string) =>
    apiClient
      .get<{ deleted_ids: string[]; items: { record_id: string; deleted_at: string | null }[] }>(
        `/tables/${tableId}/tombstones`,
        since ? { params: { since } } : undefined,
      )
      .then((r) => r.data.deleted_ids),

  formulaPreview: (tableId: string, values: Record<string, unknown>) =>
    apiClient
      .post<Record<string, unknown>>(`/tables/${tableId}/formula-preview`, { values })
      .then((r) => r.data),

  globalSearch: (_orgId: string, appId: string, q: string) =>
    apiClient
      .get<GlobalSearchResult[]>(`/apps/${appId}/search`, { params: { q, per_table: 5 } })
      .then((r) => r.data),

  listOrgTables: (orgId: string) =>
    apiClient.get<OrgTable[]>(`/orgs/${orgId}/tables`).then((r) => r.data),

  /** Export one or more tables (schema + records) from an app and trigger a
   *  JSON-file download. Works for a single table or a multi-select set. */
  exportTables: async (appId: string, tableIds: string[]) => {
    let response
    try {
      response = await apiClient.post(
        `/apps/${appId}/tables/export`,
        { table_ids: tableIds },
        { responseType: 'blob' },
      )
    } catch (err: any) {
      // With responseType:'blob' the error body is a Blob, so the JSON `detail`
      // is hidden. Read it back out so the caller sees the real reason.
      const blob = err?.response?.data
      if (blob instanceof Blob) {
        try {
          const detail = JSON.parse(await blob.text())?.detail
          if (detail) err.response.data = { detail }
        } catch { /* not JSON — leave as-is */ }
      }
      throw err
    }
    const url = URL.createObjectURL(response.data as Blob)
    const a = document.createElement('a')
    a.href = url
    a.download = `pike-${tableIds.length > 1 ? 'tables' : 'table'}-${appId.slice(0, 8)}.json`
    a.click()
    URL.revokeObjectURL(url)
  },

  /** Import a tables bundle (schema + records) into an existing app. */
  importTables: async (appId: string, file: File) => {
    const fd = new FormData()
    fd.append('file', file)
    const response = await apiClient.post<{ tables: { id: string; name: string; records: number }[] }>(
      `/apps/${appId}/tables/import`,
      fd,
      { headers: { 'Content-Type': undefined } },
    )
    return response.data
  },
}

/** The org's data model as its own asset: published, exported, imported and
 *  compared on its own, separately from any app.
 *
 *  An app bundle names the tables it uses and binds to them; it no longer
 *  carries them. These are where the schema itself travels. */
export const dataModelApi = {
  /** Version, both fingerprints, and whether they have parted company. */
  status: (orgId: string) =>
    apiClient.get<DataModelStatus>(`/orgs/${orgId}/data-model`).then((r) => r.data),

  /** Mint the next version from the model as it stands.
   *
   *  Explicit rather than automatic on every schema edit: a version is a
   *  statement that this shape is meant to be shipped, and a number that moved
   *  on its own every time someone added a column would say nothing. */
  publish: (orgId: string, releaseNotes?: string) =>
    apiClient
      .post<DataModelVersion>(`/orgs/${orgId}/data-model/publish`, {
        release_notes: releaseNotes?.trim() || null,
      })
      .then((r) => r.data),

  /** Download the whole model as a `.zip`. Rows are opt-in per table —
   *  `recordTables` is the set of table IDs whose records travel. */
  exportModel: async (
    orgId: string,
    opts?: { recordTables?: string[]; includeAttachments?: boolean; filename?: string },
  ) => {
    const response = await apiClient.post(
      `/orgs/${orgId}/data-model/export`,
      {
        record_tables: opts?.recordTables ?? [],
        include_attachments: opts?.includeAttachments ?? false,
      },
      { responseType: 'blob' },
    )
    const url = URL.createObjectURL(response.data as Blob)
    const a = document.createElement('a')
    a.href = url
    a.download = opts?.filename ?? `pike-data-model-${orgId.slice(0, 8)}.zip`
    a.click()
    URL.revokeObjectURL(url)
  },

  /** What importing this bundle would do. Takes the MANIFEST the browser
   *  already read out of the head of the zip, so previewing a multi-gigabyte
   *  bundle costs one small JSON POST. */
  importPlan: (orgId: string, manifest: Record<string, unknown>) =>
    apiClient
      .post<DataModelImportPlan>(`/orgs/${orgId}/data-model/import/plan`, { manifest })
      .then((r) => r.data),

  /** Converge the org onto the model in the bundle, then stamp its version.
   *  Org-scoped like the model; works in an org with no apps. */
  importModel: (orgId: string, file: File, recordMode: 'merge' | 'replace' = 'merge') => {
    const fd = new FormData()
    fd.append('file', file)
    fd.append('record_mode', recordMode)
    return apiClient
      .post<DataModelImportResult>(`/orgs/${orgId}/data-model/import`, fd, {
        headers: { 'Content-Type': undefined },
      })
      .then((r) => r.data)
  },
}

export interface GlobalSearchResult {
  table_id: string
  table_name: string
  record_id: string
  fields: Record<string, string | null>
}
