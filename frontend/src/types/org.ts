export interface Org {
  id: string
  name: string
  slug: string
  members_can_create_apps: boolean
  app_creation_role: 'member' | 'admin' | 'owner'
  /** Postgres schema holding the physical tables of every app in this org
   *  (e.g. `org_acme_a1b2c3`). Null only until the schema is provisioned,
   *  which happens before the org's first table can be created. */
  db_schema: string | null
  /** Which shard holds this org's records. Null means it has never been placed
   *  and resolves to `DEFAULT_SHARD_ID` — the same server, a different fact. */
  shard_id: string | null
  /** `moving` is why an otherwise healthy org returns 503 from every record
   *  route: `scripts/move_org.py` has quiesced it for the duration of a move. */
  data_plane_status: 'active' | 'moving'
  created_at: string
  updated_at: string
}

export interface OrgMembership {
  id: string
  user_id: string
  org_id: string
  role: string
  created_at: string
}
