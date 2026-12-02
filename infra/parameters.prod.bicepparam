using './main.bicep'

// K-Base PRODUCTION parameters.
//
// Secrets are intentionally blank in this file — pass them at deploy time as
// CLI overrides (a later --parameters wins), the same pattern deploy.sh uses:
//   az deployment group create -g <rg> -f infra/main.bicep \
//     --parameters infra/parameters.prod.bicepparam \
//     --parameters postgresAdminPassword='<pw>' secretKey='<hex64>'
// IMPORTANT: every full redeploy must re-pass the secure parameters, or the
// Container App secrets get blanked.

// Azure region. Confirm before the FIRST deploy — the resource group and
// region are effectively permanent (Postgres/storage names embed
// uniqueString(resourceGroup().id); recreating the RG changes FQDNs).
param location = 'eastus2'

param environment = 'prod'
param appName = 'kbase'

// PostgreSQL password — DO NOT commit a value. Pass via CLI override.
param postgresAdminPassword = ''

// JWT secret — generate with: openssl rand -hex 32. DO NOT commit; CLI override.
param secretKey = ''

// Confirm the final production super-admin list before go-live.
param superAdminEmails = 'tleach@pike.com,kuddaraju@pike.com,kcaballero@pike.com,TPrasannaKumar-Hexaware@pike.com'

// ── Microsoft SSO ────────────────────────────────────────────────────────────
// Leave empty for the initial bootstrap: a non-empty client secret deploys a
// Key Vault and the backend BLOCKS BOOT if the vault fetch fails (first boot
// can race RBAC propagation). Enable in a follow-up redeploy once the prod
// Entra app registration exists (production deployment guide, "Microsoft SSO
// enablement"): set microsoftClientId/microsoftTenantId here and pass
// microsoftClientSecretValue as a CLI override.
param microsoftClientId = ''
param microsoftClientSecretValue = ''
param microsoftTenantId = ''

// ── Image tags ───────────────────────────────────────────────────────────────
// 'latest' is only used by the manual bootstrap; every prod-* tag deploy pins
// the Container Apps to :<git-sha> images via az containerapp update.
param backendImageTag = 'latest'
param frontendImageTag = 'latest'

// ── Blob storage ─────────────────────────────────────────────────────────────
// Managed standalone via infra/params/storage.prod.bicepparam; apps point at it
// under App Settings > Integrations > Azure Blob Storage. Set true ONLY to have
// the full stack own a storage account — never run both (two accounts).
param deployStorage = false
param attachmentsContainerName = 'attachments'

// ── Custom domain ────────────────────────────────────────────────────────────
// Leave empty for bootstrap (CORS/SSO/invite links use the Container Apps
// default FQDN). AFTER kbase.pike.com is bound to the frontend Container App,
// set this to 'https://kbase.pike.com' and redeploy. Never flip FRONTEND_URL
// with az containerapp update — the next Bicep deploy would silently revert it.
param customFrontendUrl = ''

// ── Runtime (optional external workflow runner) ──────────────────────────────
// The backend auto-creates an embedded Default Runtime, so this can stay off.
// To add a dedicated runner: generate a pk_rt_ key on the Runtimes admin page,
// then redeploy with deployRuntime=true and runtimeKey passed as a CLI override.
param deployRuntime = false

// ── Data-plane shards ────────────────────────────────────────────────────────
// 0 = single database: every org's records stay on the control server, which is
// where prod starts and stays until one server's CPU/IO/connections are the
// limit. Raising it provisions that many additional Flexible Servers (shard1,
// shard2, ...) and wires their DSNs into the backend as a secret; it does NOT
// move any org. Orgs move one at a time, in a maintenance window, with
// backend/scripts/move_org.py.
//
// Lowering it again DELETES those servers. Never lower it while an org's
// `shard_id` still points at one.
param shardCount = 0

// ── Sizing ───────────────────────────────────────────────────────────────────
// Driven by environment = 'prod' conditional defaults in main.bicep:
//   backend  2–10 replicas · 1.0 vCPU / 2Gi · concurrency 30 · CPU 65%
//   frontend 2–10 replicas · 0.5 vCPU / 1Gi · concurrency 50 · CPU 65%
//   postgres GeneralPurpose Standard_D2s_v3 · 128 GB autogrow · HA SameZone
//            30-day retention · geo-redundant backup Enabled
// Override individual values here only if prod needs to differ.
