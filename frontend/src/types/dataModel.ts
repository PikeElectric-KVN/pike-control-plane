/** The org's data model as its own versioned asset.
 *
 *  Since bundle 2.0 an app export carries no tables — it names the ones its
 *  artifacts reference and binds to what the target org already has. The schema
 *  itself moves through these routes instead, under one version number for the
 *  whole org.
 */

/** Where an org's model stands right now.
 *
 *  Two fingerprints, not one, and that is the point. `published_fingerprint` is
 *  what v7 was when it was published; `current_fingerprint` is what the org
 *  holds today. An org can sit at v7 and no longer be v7 — one hand-added
 *  column does it — and `drifted` is how a version chip can say so instead of
 *  quietly lying. Never published is `null`, not `0`. */
export interface DataModelStatus {
  version_number: number | null
  published_fingerprint: string | null
  published_at: string | null
  release_notes: string | null
  current_fingerprint: string
  drifted: boolean
}

export interface DataModelVersion {
  version_number: number
  fingerprint: string
  published_at?: string
  release_notes?: string | null
}

/** One table as a model bundle describes it. */
export interface ModelBundleTable {
  _eid: string
  name: string
  display_name?: string | null
  description?: string | null
  fields?: unknown[]
  record_count?: number
  /** Whether this table's ROWS travel. Opt-in per table at export. */
  has_records?: boolean
}

/** The head of a `pike-data-model` bundle — read out of the zip in the browser,
 *  the same way an app bundle's manifest is. */
export interface DataModelManifest extends Record<string, unknown> {
  kind?: string
  /** The FILE format's version, not the org data model's. */
  version?: number
  exported_at?: string
  data_model_version?: {
    version_number: number | null
    fingerprint?: string | null
    published_fingerprint?: string | null
    drifted?: boolean
  }
  org?: { name?: string; db_schema?: string | null }
  export_options?: { record_tables?: string[]; include_attachments?: boolean }
  counts?: { tables?: number; records?: number; attachments?: number; attachment_bytes?: number }
  tables?: ModelBundleTable[]
  relationships?: unknown[]
}

/** What importing a model bundle would do, before it does it.
 *
 *  Converge, never copy: a table the org already has by name is matched and
 *  extended. `drops` is always empty and `columns_extra` names what the target
 *  has that the bundle does not — the difference between a user expecting a
 *  mirror and a user expecting a merge. */
export interface DataModelImportPlan {
  kind: string
  version: { bundle: number | null; target: number | null; blocked: boolean }
  fingerprint: { bundle: string | null; target: string; target_drifted: boolean }
  tables: { create: string[]; match: string[] }
  columns: {
    add: Array<{ table: string; column: string; to: string }>
    /** Same column, different type. Reported, never applied — the thing on the
     *  other side of a retype is somebody's records. */
    retype_refused: Array<{ table: string; column: string; from: string; to: string }>
  }
  columns_extra: Array<{ table: string; column: string; from: string }>
  relationships: { add: number }
  records: { tables: string[]; estimate: number }
  drops: string[]
}

export interface DataModelImportResult {
  org_id: string
  created: Array<{ id: string; name: string }>
  matched: Array<{ id: string; name: string; fields_added: number }>
  fields_added: number
  records: { written: number; deleted: number }
  attachments: number
  /** Null when the bundle carried no version — nothing to stamp. */
  data_model_version: { version_number: number; fingerprint: string } | null
  issues?: Array<{ severity: 'warning' | 'error'; kind: string; entity: string; detail: string }>
}
