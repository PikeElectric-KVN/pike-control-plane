using './main.bicep'

// ── Required — fill these in before deploying ────────────────────────────────

// Azure region (run `az account list-locations -o table` to find yours)
param location = 'eastus2'

param environment = 'dev'
param appName = 'kbase'

// PostgreSQL password for the Azure Flexible Server instance
param postgresAdminPassword = ''

// JWT secret — generate with: openssl rand -hex 32
param secretKey = ''

// SendGrid keys are no longer platform-level — configure them per-app under
// App Settings > Integrations or per-org under Org Settings > Integrations.

param superAdminEmails = 'tleach@pike.com,kuddaraju@pike.com'

// ── Microsoft OAuth — leave empty strings to disable ────────────────────────
param microsoftClientId = ''
param microsoftClientSecretValue = ''
param microsoftTenantId = ''

// ── Image tags (updated by CI/CD pipeline after each build) ─────────────────
param backendImageTag = 'latest'
param frontendImageTag = 'latest'

// ── Blob storage for file & SVG attachments ─────────────────────────────────
// OFF by default: storage is managed standalone (deploy
// infra/params/storage.bicepparam) and apps point at it under App Settings >
// Integrations > Azure Blob Storage. Set true ONLY to have the full stack own a
// storage account — and then do NOT also run the standalone param (two accounts).
param deployStorage = false
param attachmentsContainerName = 'attachments'

// ── Data-plane shards ────────────────────────────────────────────────────────
// Dev stays on a single database deliberately. B1ms allows 35 user connections
// and has no PgBouncer, so a shard server would take connections from a budget
// that is already the tightest thing in the environment and hold no orgs.
param shardCount = 0

// ── Sizing overrides (defaults are driven by environment = 'dev' above) ──────
// For prod, set environment = 'prod' and these will auto-apply via conditional
// defaults. Override here only if you need values different from the defaults.
//
// Dev defaults (active when environment = 'dev'):
//   backendMinReplicas  = 1    backendMaxReplicas  = 3
//   backendCpu          = '0.5'  backendMemory       = '1Gi'
//   backendHttpConcurrency = 50  backendCpuScaleThreshold = 70
//   frontendMinReplicas = 1    frontendMaxReplicas = 3
//   frontendCpu         = '0.25' frontendMemory      = '0.5Gi'
//   frontendHttpConcurrency = 100  frontendCpuScaleThreshold = 70
//   postgresTier        = 'Burstable'      postgresSkuName = 'Standard_B1ms'
//   postgresStorageSizeGB = 32             postgresStorageAutoGrow = 'Enabled'
//   postgresHighAvailability = 'Disabled'  postgresBackupRetentionDays = 7
//   postgresGeoRedundantBackup = 'Disabled'
//
// Prod defaults (active when environment = 'prod'):
//   backendMinReplicas  = 2    backendMaxReplicas  = 10
//   backendCpu          = '1.0'  backendMemory       = '2Gi'
//   backendHttpConcurrency = 30  backendCpuScaleThreshold = 65
//   frontendMinReplicas = 2    frontendMaxReplicas = 10
//   frontendCpu         = '0.5'  frontendMemory      = '1Gi'
//   frontendHttpConcurrency = 50   frontendCpuScaleThreshold = 65
//   postgresTier        = 'GeneralPurpose'   postgresSkuName = 'Standard_D2s_v3'
//   postgresStorageSizeGB = 128              postgresStorageAutoGrow = 'Enabled'
//   postgresHighAvailability = 'SameZone'    postgresBackupRetentionDays = 30
//   postgresGeoRedundantBackup = 'Enabled'
