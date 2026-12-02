// K-Base — Azure Container Apps + PostgreSQL
// Deploy: az deployment group create -g <rg> -f infra/main.bicep -p infra/parameters.bicepparam

@description('Azure region for all resources')
param location string = resourceGroup().location

@description('Environment label appended to resource names')
@allowed(['dev', 'staging', 'prod'])
param environment string = 'dev'

@description('Display name of this environment in the app-promotion chain (e.g. Dev, QA, UAT, Prod). Defaults to the environment parameter.')
param environmentDisplayName string = environment == 'prod' ? 'Prod' : (environment == 'dev' ? 'Dev' : environment)

@description('Short application identifier used in resource names')
param appName string = 'kbase'

// ── Images ──────────────────────────────────────────────────────────────────
@description('Docker image tag for the backend container')
param backendImageTag string = 'latest'

@description('Docker image tag for the frontend container')
param frontendImageTag string = 'latest'

// ── PostgreSQL ───────────────────────────────────────────────────────────────
@description('PostgreSQL administrator username')
param postgresAdminLogin string = 'pikeadmin'

@secure()
@description('PostgreSQL administrator password')
param postgresAdminPassword string

// ── Application secrets ──────────────────────────────────────────────────────
@secure()
@description('JWT signing secret — generate with: openssl rand -hex 32')
param secretKey string

@description('Comma-separated list of super-admin email addresses')
param superAdminEmails string

// ── Deployment phases ────────────────────────────────────────────────────────
@description('Set to false to deploy only infrastructure (ACR, CAE, Postgres) without Container Apps. Used by deploy.sh to push images before deploying apps.')
param deployApps bool = true

// ── Blob storage (file & SVG attachments) ────────────────────────────────────
// Default OFF: the storage account is managed separately (deploy
// infra/modules/storageAccount.bicep via infra/params/storage.bicepparam) so it
// has its own lifecycle, and apps point at it via App Settings > Integrations >
// Azure Blob Storage. Set deployStorage=true ONLY if you want the full-stack
// deploy to own a storage account too — do NOT also run the standalone param, or
// you'll get two accounts.
@description('Deploy an Azure Storage account + container as part of the full stack and wire it into the backend as the platform default. Leave false when storage is managed standalone via params/storage.bicepparam.')
param deployStorage bool = false

@description('Blob container name attachments are uploaded to (becomes PLATFORM_AZURE_STORAGE_CONTAINER).')
param attachmentsContainerName string = 'attachments'

// ── Backend sizing ───────────────────────────────────────────────────────────
@description('Minimum backend replicas (prod: 2, dev: 1)')
param backendMinReplicas int = environment == 'prod' ? 2 : 1

@description('Maximum backend replicas (prod: 10, dev: 3)')
param backendMaxReplicas int = environment == 'prod' ? 10 : 3

@description('Backend vCPU allocation per replica (prod: 1.0, dev: 0.5)')
param backendCpu string = environment == 'prod' ? '1.0' : '0.5'

@description('Backend memory per replica (prod: 2Gi, dev: 1Gi)')
param backendMemory string = environment == 'prod' ? '2Gi' : '1Gi'

@description('Concurrent HTTP requests per backend replica before scaling out (prod: 30, dev: 50)')
param backendHttpConcurrency int = environment == 'prod' ? 30 : 50

@description('CPU utilisation % threshold to trigger backend scale-out (prod: 65, dev: 70)')
param backendCpuScaleThreshold int = environment == 'prod' ? 65 : 70

// Connection budget. The cap is per SERVER but the pool is per REPLICA, so the
// number that matters is (pool + overflow) x backendMaxReplicas against the
// tier's max-user-connections (Burstable B1ms = 35, GeneralPurpose D2s_v3 = 844).
//   dev  : (4 + 4)   x 3  =  24 of 35   <- leaves room for migrations and psql
//   prod : (10 + 10) x 10 = 200 of 844
// Left on SQLAlchemy's 5 + 10 default, dev would reach 45 and exceed its cap.
@description('SQLAlchemy pool size per backend replica (prod: 10, dev: 4)')
param backendDbPoolSize int = environment == 'prod' ? 10 : 4

@description('SQLAlchemy overflow connections per backend replica (prod: 10, dev: 4)')
param backendDbMaxOverflow int = environment == 'prod' ? 10 : 4

// ── Data-plane shards ────────────────────────────────────────────────────────
// An org's record data can live on a shard: a separate Postgres server holding
// many orgs, each still in its own schema (see backend/app/db/routing.py).
// Empty means single-database — the default shard maps to DATABASE_URL and the
// deployment behaves exactly as it did before sharding existed. Dev stays
// there deliberately: B1ms allows 35 user connections and offers no PgBouncer,
// so a second shard costs connections and buys nothing.
//
// Adding a shard adds (shardPool + shardOverflow) x backendMaxReplicas
// connections to THAT server, not to the control server. Prod at 3 shards:
// control 200 of 844, each shard 80 of its own cap.
//
// `shardCount` provisions that many Flexible Servers and BUILDS the DSN string
// from them. `backendDbShardDsns` is the escape hatch for servers this template
// does not own (an existing server, another subscription, a managed service);
// when it is set it wins outright and no shard servers are provisioned here.
@description('Number of data-plane shard servers to provision. 0 = single database (dev). Each one is a full Flexible Server holding many orgs.')
@minValue(0)
@maxValue(8)
param shardCount int = 0

// Numbered from ONE, not zero. `shard0` is the backend's DEFAULT_SHARD_ID and
// already resolves to DATABASE_URL — the control server — for every org whose
// `orgs.shard_id` is NULL (see config.shard_dsns). Handing that name to a
// freshly-provisioned empty server would silently repoint every unmoved org at
// a database that does not hold their schemas.
var shardIds = [for i in range(0, shardCount): 'shard${i + 1}']

// Server names are derived up front rather than read back from the module
// outputs, because the DSN string cannot be built from those outputs at all:
// indexing a module collection needs a loop variable, and Bicep rejects one
// inside a lambda (BCP247) while a variable copy-loop rejects the runtime
// `outputs` property. Names are start-time values, so this form works — at the
// cost of mirroring the module's FQDN and port rules below. The name salt
// differs per shard so a redeploy cannot collide with a still-reserved name
// from a deleted sibling; Flexible Server FQDNs are globally unique across
// all of Azure.
var shardServerNames = [for i in range(0, shardCount): '${prefix}-pgfs-s${i + 1}-${uniqueString(resourceGroup().id, 'shard${i + 1}')}']

// Shards hold RECORDS, so they inherit the control server's durability settings
// (HA, backup retention, geo-redundancy, auto-grow) rather than getting weaker
// ones. Only the compute/storage size is separately tunable: a shard serves a
// subset of orgs and needs no headroom for the metadata/RBAC read traffic that
// every request sends to the control DB.
@description('Postgres SKU tier for shard servers (defaults to the control server tier)')
@allowed(['Burstable', 'GeneralPurpose', 'MemoryOptimized'])
param shardPostgresTier string = environment == 'prod' ? 'GeneralPurpose' : 'Burstable'

@description('Postgres SKU name for shard servers (defaults to the control server SKU)')
param shardPostgresSkuName string = environment == 'prod' ? 'Standard_D2s_v3' : 'Standard_B1ms'

@description('Initial storage in GB per shard server (prod: 128, dev: 32)')
param shardPostgresStorageSizeGB int = environment == 'prod' ? 128 : 32

@secure()
@description('Shard DSNs as `shard1=postgresql+asyncpg://...;shard2=...`. Set ONLY to point at servers this template does not provision; overrides shardCount. Empty + shardCount=0 = single database.')
param backendDbShardDsns string = ''

@description('Pool size per backend replica for each shard engine (prod: 5, dev: 2)')
param backendDbShardPoolSize int = environment == 'prod' ? 5 : 2

@description('Overflow connections per backend replica for each shard engine (prod: 5, dev: 2)')
param backendDbShardMaxOverflow int = environment == 'prod' ? 5 : 2

// ── Frontend sizing ──────────────────────────────────────────────────────────
@description('Minimum frontend replicas (prod: 2, dev: 1)')
param frontendMinReplicas int = environment == 'prod' ? 2 : 1

@description('Maximum frontend replicas (prod: 10, dev: 3)')
param frontendMaxReplicas int = environment == 'prod' ? 10 : 3

@description('Frontend vCPU allocation per replica (prod: 0.5, dev: 0.25)')
param frontendCpu string = environment == 'prod' ? '0.5' : '0.25'

@description('Frontend memory per replica (prod: 1Gi, dev: 0.5Gi)')
param frontendMemory string = environment == 'prod' ? '1Gi' : '0.5Gi'

@description('Concurrent HTTP requests per frontend replica before scaling out (prod: 50, dev: 100)')
param frontendHttpConcurrency int = environment == 'prod' ? 50 : 100

@description('CPU utilisation % threshold to trigger frontend scale-out (prod: 65, dev: 70)')
param frontendCpuScaleThreshold int = environment == 'prod' ? 65 : 70

// ── Postgres sizing ──────────────────────────────────────────────────────────
@description('Postgres SKU tier (prod: GeneralPurpose, dev: Burstable)')
@allowed(['Burstable', 'GeneralPurpose', 'MemoryOptimized'])
param postgresTier string = environment == 'prod' ? 'GeneralPurpose' : 'Burstable'

@description('Postgres SKU name (prod: Standard_D2s_v3 = 2 vCores, dev: Standard_B1ms = 1 vCore)')
param postgresSkuName string = environment == 'prod' ? 'Standard_D2s_v3' : 'Standard_B1ms'

@description('Postgres initial storage size in GB (prod: 128, dev: 32)')
param postgresStorageSizeGB int = environment == 'prod' ? 128 : 32

@description('Enable Postgres storage auto-grow so the disk expands automatically under load')
param postgresStorageAutoGrow string = 'Enabled'

@description('High-availability mode (prod: SameZone, dev: Disabled)')
@allowed(['Disabled', 'SameZone', 'ZoneRedundant'])
param postgresHighAvailability string = environment == 'prod' ? 'SameZone' : 'Disabled'

@description('Backup retention in days (prod: 30, dev: 7)')
param postgresBackupRetentionDays int = environment == 'prod' ? 30 : 7

@description('Geo-redundant backup (prod: Enabled, dev: Disabled)')
@allowed(['Enabled', 'Disabled'])
param postgresGeoRedundantBackup string = environment == 'prod' ? 'Enabled' : 'Disabled'

// Off by default even in prod: toggling pgbouncer.enabled RESTARTS the server,
// so it should be turned on deliberately in a maintenance window rather than
// arriving with an unrelated redeploy. Has no effect on Burstable (dev), which
// has no built-in PgBouncer.
@description('Enable the built-in PgBouncer pooler. Requires GeneralPurpose/MemoryOptimized and causes a server restart.')
param postgresEnablePgBouncer bool = false

// ── Runtime ──────────────────────────────────────────────────────────────────
@description('Set to true to deploy the standalone workflow runtime container alongside the backend')
param deployRuntime bool = false

@secure()
@description('Runtime API key for the default runtime (pk_rt_... — generate from the Runtimes admin page). Required when deployRuntime=true.')
param runtimeKey string = ''

@description('Minimum runtime replicas (prod: 2, dev: 1)')
param runtimeMinReplicas int = environment == 'prod' ? 2 : 1

@description('Maximum runtime replicas')
param runtimeMaxReplicas int = environment == 'prod' ? 5 : 2

@description('Runtime vCPU per replica')
param runtimeCpu string = environment == 'prod' ? '1.0' : '0.5'

@description('Runtime memory per replica')
param runtimeMemory string = environment == 'prod' ? '2Gi' : '1Gi'

// ── Microsoft OAuth (optional) ───────────────────────────────────────────────
@description('Azure AD app registration client ID (leave empty to skip OAuth)')
param microsoftClientId string = ''

@secure()
@description('Microsoft client secret — stored in Key Vault, never passed directly to the container')
param microsoftClientSecretValue string = ''

@description('Azure AD tenant ID — use "common" for multi-tenant')
param microsoftTenantId string = 'common'

// ── Custom domain (optional) ─────────────────────────────────────────────────
// Once a custom domain is bound to the frontend Container App (az containerapp
// hostname add/bind), set this so FRONTEND_URL follows it. FRONTEND_URL is the
// backend's ONLY allowed CORS origin and also drives SSO post-login redirects
// and invitation-email links — set it here (not via az containerapp update),
// otherwise the next Bicep deploy silently reverts it to the default FQDN.
@description('Full frontend origin after a custom domain is bound (e.g. https://kbase.pike.com). Leave empty to use the Container Apps default FQDN.')
param customFrontendUrl string = ''

// ── Error detail exposure ────────────────────────────────────────────────────
@description('Include exception details in API 500 responses (backend EXPOSE_ERROR_DETAIL). The backend code defaults to true when the variable is unset; keep this false in prod.')
param exposeErrorDetail bool = environment != 'prod'

// ── Derived names ────────────────────────────────────────────────────────────
var prefix = '${appName}-${environment}'
var acrName = replace('${prefix}acr', '-', '') // ACR names: alphanumeric only

var tags = {
  application: appName
  environment: environment
  managedBy: 'bicep'
}

// ── Log Analytics ────────────────────────────────────────────────────────────
module logAnalytics 'modules/logAnalytics.bicep' = {
  name: 'logAnalytics'
  params: {
    name: '${prefix}-laws'
    location: location
    tags: tags
  }
}

// ── Container Registry ───────────────────────────────────────────────────────
module acr 'modules/containerRegistry.bicep' = {
  name: 'containerRegistry'
  params: {
    name: acrName
    location: location
    tags: tags
    sku: environment == 'prod' ? 'Standard' : 'Basic'
  }
}

var caeName = '${prefix}-cae'

// ── Container Apps Environment ───────────────────────────────────────────────
module cae 'modules/containerAppsEnvironment.bicep' = {
  name: 'containerAppsEnv'
  params: {
    name: caeName
    location: location
    tags: tags
    logAnalyticsWorkspaceId: logAnalytics.outputs.workspaceId
    logAnalyticsWorkspaceKey: logAnalytics.outputs.primarySharedKey
  }
}

// ── PostgreSQL Flexible Server ───────────────────────────────────────────────
// Azure Database for PostgreSQL Flexible Server — works for all environments.
// A postgres Container App cannot expose TCP within a Consumption-plan CAE,
// so we use Flexible Server instead (Burstable B1ms, ~$12/month for dev).
// Flexible Server FQDNs must be globally unique across all of Azure, so append
// a resource-group-derived suffix to avoid name-reservation conflicts on redeploy.
var postgresServerName = '${prefix}-pgfs-${uniqueString(resourceGroup().id)}'

module postgres 'modules/postgresFlexibleServer.bicep' = {
  name: 'postgres'
  params: {
    name: postgresServerName
    location: location
    tags: tags
    databaseName: 'pikedb'
    administratorLogin: postgresAdminLogin
    administratorPassword: postgresAdminPassword
    tier: postgresTier
    skuName: postgresSkuName
    storageSizeGB: postgresStorageSizeGB
    storageAutoGrow: postgresStorageAutoGrow
    highAvailabilityMode: postgresHighAvailability
    enablePgBouncer: postgresEnablePgBouncer
    backupRetentionDays: postgresBackupRetentionDays
    geoRedundantBackup: postgresGeoRedundantBackup
  }
}

// ── Data-plane shard servers ─────────────────────────────────────────────────
// One Flexible Server per shard, each holding many orgs' schemas plus the
// data-plane row tables. Empty at shardCount = 0, which is the dev default.
//
// Every shard needs the VECTOR extension allow-listed — `kb_chunks.embedding`
// is a pgvector column and the data-plane baseline runs `CREATE EXTENSION` on
// each shard — and the module's `allowedExtensions` default already carries it.
module shardPostgres 'modules/postgresFlexibleServer.bicep' = [for i in range(0, shardCount): {
  name: 'postgres-${shardIds[i]}'
  params: {
    name: shardServerNames[i]
    location: location
    tags: union(tags, { shard: shardIds[i] })
    databaseName: 'pikedb'
    administratorLogin: postgresAdminLogin
    administratorPassword: postgresAdminPassword
    tier: shardPostgresTier
    skuName: shardPostgresSkuName
    storageSizeGB: shardPostgresStorageSizeGB
    storageAutoGrow: postgresStorageAutoGrow
    highAvailabilityMode: postgresHighAvailability
    enablePgBouncer: postgresEnablePgBouncer
    backupRetentionDays: postgresBackupRetentionDays
    geoRedundantBackup: postgresGeoRedundantBackup
  }
}]

// Construct stable FQDNs from the environment default domain so that both
// apps can reference each other's URL without a circular dependency.
var backendFqdn = '${prefix}-backend.${cae.outputs.defaultDomain}'
var frontendFqdn = '${prefix}-frontend.${cae.outputs.defaultDomain}'
var backendUrl = 'https://${backendFqdn}'
var frontendUrl = customFrontendUrl != '' ? customFrontendUrl : 'https://${frontendFqdn}'

// SSL is required for Azure Database for PostgreSQL Flexible Server.
// asyncpg accepts ?ssl=require; alembic (psycopg2) uses sslmode=require.
// The password is URL-encoded so reserved characters (@ : / ? #) don't corrupt
// the connection string — an unencoded '@' in the password would otherwise be
// parsed as the userinfo/host separator and break host resolution.
// Port follows the pooler: 6432 when PgBouncer is on, 5432 direct.
var databaseUrl = 'postgresql+asyncpg://${postgresAdminLogin}:${uriComponent(postgresAdminPassword)}@${postgres.outputs.fullyQualifiedDomainName}:${postgres.outputs.port}/pikedb?ssl=require'

// Same DSN shape per shard, joined into the `shard_id=dsn;...` form
// `Settings.shard_dsns` parses. `join` of an empty array is an empty string, so
// shardCount = 0 produces exactly the value the single-database path expects.
// An explicit backendDbShardDsns wins — that is the point of the escape hatch.
//
// FQDN and port mirror postgresFlexibleServer.bicep rather than reading its
// outputs (see shardServerNames): a Flexible Server with public access answers
// on `<name>.postgres.database.azure.com`, and the module's `pgBouncerActive`
// is `enablePgBouncer && tier != 'Burstable'`. Both must be changed together.
var shardPort = (postgresEnablePgBouncer && shardPostgresTier != 'Burstable') ? 6432 : 5432
var shardDsnEntries = [for i in range(0, shardCount): '${shardIds[i]}=postgresql+asyncpg://${postgresAdminLogin}:${uriComponent(postgresAdminPassword)}@${shardServerNames[i]}.postgres.database.azure.com:${shardPort}/pikedb?ssl=require']
var shardDsns = backendDbShardDsns != '' ? backendDbShardDsns : join(shardDsnEntries, ';')

// `assert_connection_budget` checks every server against ONE cap, so when the
// shards run a different tier than the control server the SMALLER cap is the
// only safe one to hand it: measuring a Burstable shard against D2s_v3's 844
// would wave through a pool configuration that shard cannot serve. Externally
// supplied DSNs (backendDbShardDsns) point at servers of unknown tier, so
// there the control cap is the best this template can know.
var controlMaxUserConnections = postgresTier == 'Burstable' ? 35 : 844
var shardMaxUserConnections = shardPostgresTier == 'Burstable' ? 35 : 844
var dbMaxUserConnections = shardCount == 0 ? controlMaxUserConnections : min(controlMaxUserConnections, shardMaxUserConnections)

// ── Storage account (file & SVG attachments) ─────────────────────────────────
// StorageV2 with shared-key + SAS enabled (the app mints short-lived read SAS
// URLs for the browser). Globally-unique, ≤24-char, lowercase-alphanumeric name.
var storageAccountName = take(toLower(replace('${prefix}st${uniqueString(resourceGroup().id)}', '-', '')), 24)

module storage 'modules/storageAccount.bicep' = if (deployStorage) {
  name: 'storageAccount'
  params: {
    name: storageAccountName
    location: location
    tags: tags
    containerName: attachmentsContainerName
    skuName: environment == 'prod' ? 'Standard_GRS' : 'Standard_LRS'
    allowedCorsOrigins: [frontendUrl]
  }
}

// ── Backend Container App ────────────────────────────────────────────────────
module backend 'modules/backendContainerApp.bicep' = if (deployApps) {
  name: 'backendContainerApp'
  params: {
    name: '${prefix}-backend'
    environmentName: environmentDisplayName
    location: location
    tags: tags
    containerAppsEnvironmentId: cae.outputs.environmentId
    containerRegistryLoginServer: acr.outputs.loginServer
    containerRegistryAdminUsername: acr.outputs.adminUsername
    containerRegistryAdminPassword: acr.outputs.adminPassword
    imageTag: backendImageTag
    databaseUrl: databaseUrl
    secretKey: secretKey
    superAdminEmails: superAdminEmails
    microsoftClientId: microsoftClientId
    microsoftTenantId: microsoftTenantId
    backendUrl: backendUrl
    frontendUrl: frontendUrl
    azureKeyVaultUrl: microsoftClientSecretValue != '' ? 'https://${prefix}-kv.vault.azure.net/' : ''
    exposeErrorDetail: exposeErrorDetail
    storageConnectionString: deployStorage ? storage.outputs.connectionString : ''
    storageContainerName: deployStorage ? attachmentsContainerName : ''
    minReplicas: backendMinReplicas
    maxReplicas: backendMaxReplicas
    cpu: backendCpu
    memory: backendMemory
    httpConcurrency: backendHttpConcurrency
    cpuScaleThreshold: backendCpuScaleThreshold
    dbPoolSize: backendDbPoolSize
    dbMaxOverflow: backendDbMaxOverflow
    dbShardDsns: shardDsns
    dbShardPoolSize: backendDbShardPoolSize
    dbShardMaxOverflow: backendDbShardMaxOverflow
    // Turns on the backend's startup budget assertion. The tier's
    // max-user-connections, so a pool configuration that cannot fit fails the
    // boot instead of surfacing as "sorry, too many clients already" mid-load.
    dbMaxUserConnections: dbMaxUserConnections
  }
  // Explicit because the shard DSNs are built from NAMES, not from the module
  // outputs, so Bicep infers no dependency from them. Without this the backend
  // can start — and run the data-plane migrations its boot performs on every
  // configured shard — against servers that do not exist yet.
  dependsOn: [shardPostgres]
}

// ── Key Vault (stores Microsoft client secret) ───────────────────────────────
module kv 'modules/keyVault.bicep' = if (deployApps && microsoftClientSecretValue != '') {
  name: 'keyVault'
  params: {
    name: '${prefix}-kv'
    location: location
    tags: tags
    principalId: backend.outputs.principalId ?? ''
    microsoftClientSecretValue: microsoftClientSecretValue
  }
}

// ── Frontend Container App ───────────────────────────────────────────────────
// NOTE: The frontend image must be built with:
//   docker build --build-arg VITE_API_BASE_URL=<backendUrl>/api/v1 -t pike-frontend .
// Run `az deployment group show` to retrieve backendUrl, build & push, then redeploy.
module frontend 'modules/frontendContainerApp.bicep' = if (deployApps) {
  name: 'frontendContainerApp'
  params: {
    name: '${prefix}-frontend'
    location: location
    tags: tags
    containerAppsEnvironmentId: cae.outputs.environmentId
    containerRegistryLoginServer: acr.outputs.loginServer
    containerRegistryAdminUsername: acr.outputs.adminUsername
    containerRegistryAdminPassword: acr.outputs.adminPassword
    imageTag: frontendImageTag
    minReplicas: frontendMinReplicas
    maxReplicas: frontendMaxReplicas
    cpu: frontendCpu
    memory: frontendMemory
    httpConcurrency: frontendHttpConcurrency
    cpuScaleThreshold: frontendCpuScaleThreshold
  }
}

// ── Workflow Runtime Container App ───────────────────────────────────────────
// A standalone background worker that polls and executes workflow queue jobs.
// Deployed only when deployRuntime=true and runtimeKey is provided.
// The runtime runs its own pike-runtime image (built from runtime/Dockerfile and
// pushed by the deploy workflows), separate from the backend's pike-backend image.
module runtime 'modules/runtimeContainerApp.bicep' = if (deployApps && deployRuntime && runtimeKey != '') {
  name: 'runtimeContainerApp'
  params: {
    name: '${prefix}-runtime'
    location: location
    tags: tags
    containerAppsEnvironmentId: cae.outputs.environmentId
    containerRegistryLoginServer: acr.outputs.loginServer
    containerRegistryAdminUsername: acr.outputs.adminUsername
    containerRegistryAdminPassword: acr.outputs.adminPassword
    imageTag: backendImageTag
    runtimeKey: runtimeKey
    backendApiUrl: '${backendUrl}/api/v1'
    minReplicas: runtimeMinReplicas
    maxReplicas: runtimeMaxReplicas
    cpu: runtimeCpu
    memory: runtimeMemory
  }
}

// ── Outputs ──────────────────────────────────────────────────────────────────
output backendUrl string = backendUrl
output frontendUrl string = frontendUrl
output containerRegistryLoginServer string = acr.outputs.loginServer
output postgresFqdn string = postgres.outputs.fullyQualifiedDomainName
output storageAccountName string = deployStorage ? storage.outputs.name : ''
output attachmentsContainer string = deployStorage ? attachmentsContainerName : ''
