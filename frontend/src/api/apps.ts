import { apiClient } from './client'
import type { App } from '@/types'

export const appsApi = {
  list: (orgId: string) =>
    apiClient
      .get<{ items: App[] }>(`/orgs/${orgId}/apps`)
      .then((r) => r.data.items),

  get: (orgId: string, appId: string) =>
    apiClient.get<App>(`/apps/${appId}`).then((r) => r.data),

  create: (
    orgId: string,
    data: { name: string; description?: string },
  ) =>
    apiClient.post<App>(`/orgs/${orgId}/apps`, data).then((r) => r.data),

  update: (orgId: string, appId: string, data: { name?: string; description?: string; icon?: string; icon_color?: string; config?: Record<string, unknown> }) =>
    apiClient.patch<App>(`/apps/${appId}`, data).then((r) => r.data),

  delete: (_orgId: string, appId: string) =>
    apiClient.delete(`/apps/${appId}`).then((r) => r.data),

  /** Download an app as a bundle. The response streams, so it is fetched as a
   *  blob and handed to the browser rather than parsed.
   *
   *  No records option: since 2.0 an app bundle carries neither tables nor
   *  rows — it names the tables its artifacts reference and binds to the
   *  target org's own. Rows travel with the data model
   *  (`dataModelApi.exportModel`). `includeAttachments` here means files
   *  uploaded to the APP; files sitting in a record's cell go with the model.
   *
   *  Knowledge bases always travel, and so does every document's text.
   *  `includeKbEmbeddings` only adds the vectors — bulky, and regenerable in
   *  the target at the cost of re-embedding. */
  exportApp: async (
    _orgId: string,
    appId: string,
    opts?: { includeAttachments?: boolean; includeKbEmbeddings?: boolean; filename?: string },
  ) => {
    const response = await apiClient.get(`/apps/${appId}/export`, {
      responseType: 'blob',
      params: {
        include_attachments: opts?.includeAttachments ?? false,
        include_kb_embeddings: opts?.includeKbEmbeddings ?? false,
      },
    })
    const url = URL.createObjectURL(response.data)
    const a = document.createElement('a')
    a.href = url
    a.download = opts?.filename ?? `pike-app-${appId.slice(0, 8)}.zip`
    a.click()
    URL.revokeObjectURL(url)
  },

  /** What a full export would contain — counts and sizes only, no records and
   *  no files. This is what the Export modal previews. */
  exportManifest: async (appId: string): Promise<ExportManifest> => {
    const response = await apiClient.get(`/apps/${appId}/export/manifest`)
    return response.data as ExportManifest
  },

  /** What importing this bundle would do, before it does it. Takes the
   *  MANIFEST (which the browser reads locally out of the zip), not the file —
   *  so previewing a 500 MB bundle costs one small JSON POST. */
  importPlan: async (
    orgId: string,
    manifest: Record<string, unknown>,
    opts?: { targetAppId?: string; recordMode?: RecordMode },
  ): Promise<ImportPlan> => {
    const response = await apiClient.post(`/orgs/${orgId}/apps/import/plan`, {
      manifest,
      target_app_id: opts?.targetAppId,
      record_mode: opts?.recordMode ?? 'merge',
    })
    return response.data as ImportPlan
  },

  importApp: async (
    orgId: string,
    file: File,
    overrides?: {
      app_name?: string
      mode?: 'create' | 'update'
      target_app_id?: string
      record_mode?: RecordMode
    },
  ) => {
    const form = new FormData()
    form.append('file', file)
    if (overrides?.app_name) form.append('app_name', overrides.app_name)
    // No schema override: tables always land in the destination org's schema.
    // mode='update' + target_app_id → full-sync the existing app instead of
    // creating a duplicate.
    if (overrides?.mode) form.append('mode', overrides.mode)
    if (overrides?.target_app_id) form.append('target_app_id', overrides.target_app_id)
    if (overrides?.record_mode) form.append('record_mode', overrides.record_mode)
    const response = await apiClient.post(`/orgs/${orgId}/apps/import`, form, {
      headers: { 'Content-Type': 'multipart/form-data' },
    })
    return response.data as ImportResult
  },
}

/** Merge keeps the target's existing rows; replace makes the target mirror the
 *  bundle, deleting rows the bundle does not have.
 *
 *  Only a 1.x bundle still carries rows for this to mean anything. On a 2.0
 *  app bundle `replace` is refused outright rather than read as "empty every
 *  table" — rows belong to the data model now. */
export type RecordMode = 'merge' | 'replace'

/** No `records`: an app bundle has carried none since 2.0. */
export interface BundleCounts {
  tables: number
  attachments: number
  attachment_bytes: number
  /** Knowledge bases travel with the app. `kb_chunks` is what the file WOULD
   *  carry if embeddings were asked for — it is counted either way, so the
   *  modal can price the option before it is ticked. */
  knowledge_bases?: number
  kb_documents?: number
  kb_chunks?: number
}

/** The metadata head of an export — everything except records and file bytes. */
export interface ExportManifest extends Record<string, unknown> {
  pike_export_version?: string
  exported_at?: string
  counts?: BundleCounts
  app?: { name?: string }
}

/** Something the import could not carry across. An import can succeed and
 *  still have lost something; these are how it says so. */
export interface ImportIssue {
  severity: 'warning' | 'error'
  kind: string
  entity: string
  detail: string
}

export interface ImportResult {
  id: string
  name: string
  org_id: string
  updated?: boolean
  issues?: ImportIssue[]
}

export interface ImportPlan {
  mode: 'create' | 'update'
  match: { id: string; name: string } | null
  source_name?: string
  /** The bundle FILE format ("1.0" / "1.1") — not the app's version. */
  bundle_version?: string
  /**
   * The source APP's published version against the target's own.
   * `blocked` means an update would be refused with 409 APP_VERSION_CONFLICT:
   * a version only identifies a build if it lands on a target once, so a
   * target already at or past the bundle's version cannot take it.
   * Both numbers are null for an unversioned bundle (v1.0, or an unpublished
   * source), in which case nothing is enforced.
   */
  app_version: {
    bundle: number | null
    target: number | null
    blocked: boolean
  }
  export_options?: { include_attachments?: boolean; include_kb_embeddings?: boolean }
  /**
   * What the bundle's knowledge bases will cost on arrival. `embeddings_included`
   * is the one that matters: without it every document imports `pending` and
   * has to be re-embedded, which is a bill rather than a wait.
   * Absent on a bundle written before knowledge bases travelled.
   */
  knowledge_bases?: {
    count: number
    documents: number
    chunks: number
    embeddings_included: boolean
    templates: number
  }
  /**
   * Whether this org can satisfy the schema the bundle names — the one hard
   * gate on an app import since 2.0, and the reason there is no table or
   * column diff here any more. An app bundle carries no schema to diff; it
   * either binds to what is already here or is refused by name.
   *
   * `legacy_bundle` is the exception: a 1.0/1.1 file still carries its own
   * tables and the shim lands them first, so nothing it names can be missing.
   *
   * `fingerprint_matches` is three-valued on purpose. `null` means the bundle
   * carried no fingerprint to compare — not "compared and differs".
   */
  data_model: {
    legacy_bundle: boolean
    required: string[]
    bundle_version: number | null
    target_version: number | null
    fingerprint_matches: boolean | null
    missing_tables: string[]
    missing_fields: string[]
    blocked: boolean
  }
  replaced: Record<string, number>
  /** `blocked` means Replace was asked for on a bundle with no rows in it —
   *  refused on arrival, so it is greyed out here. */
  records: { mode: string; blocked: boolean }
  attachments: { count: number; bytes: number; included: boolean }
  preserved: string[]
}
