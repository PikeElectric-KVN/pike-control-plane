param name string
param location string
param tags object
param databaseName string = 'pikedb'

param administratorLogin string

@secure()
param administratorPassword string

@allowed(['Burstable', 'GeneralPurpose', 'MemoryOptimized'])
param tier string = 'Burstable'

param skuName string = 'Standard_B1ms'

@allowed(['11', '12', '13', '14', '15', '16'])
param postgresVersion string = '16'

param storageSizeGB int = 32

@allowed(['Enabled', 'Disabled'])
param storageAutoGrow string = 'Enabled'

param backupRetentionDays int = 7

@allowed(['Enabled', 'Disabled'])
param geoRedundantBackup string = 'Disabled'

@allowed(['Disabled', 'SameZone', 'ZoneRedundant'])
param highAvailabilityMode string = 'Disabled'

@description('Comma-separated Postgres extensions to allow-list via azure.extensions (e.g. VECTOR for pgvector).')
param allowedExtensions string = 'VECTOR'

@description('Enable the built-in PgBouncer pooler (port 6432). IGNORED on Burstable, which has no PgBouncer.')
param enablePgBouncer bool = false

@description('PgBouncer server-side connections per (user, database). Azure recommends starting at 2-5x vCores.')
param pgBouncerPoolSize int = 25

@description('PgBouncer client connections accepted before refusing new ones.')
param pgBouncerMaxClientConn int = 1000

resource server 'Microsoft.DBforPostgreSQL/flexibleServers@2024-08-01' = {
  name: name
  location: location
  tags: tags
  sku: {
    name: skuName
    tier: tier
  }
  properties: {
    version: postgresVersion
    administratorLogin: administratorLogin
    administratorLoginPassword: administratorPassword
    storage: {
      storageSizeGB: storageSizeGB
      autoGrow: storageAutoGrow
    }
    backup: {
      backupRetentionDays: backupRetentionDays
      geoRedundantBackup: geoRedundantBackup
    }
    highAvailability: {
      mode: highAvailabilityMode
    }
    authConfig: {
      activeDirectoryAuth: 'Disabled'
      passwordAuth: 'Enabled'
    }
  }
}

// Allow all Azure-internal traffic (Container Apps → Postgres)
resource firewallAllowAzure 'Microsoft.DBforPostgreSQL/flexibleServers/firewallRules@2024-08-01' = {
  parent: server
  name: 'AllowAllAzureServicesAndResourcesWithinAzureIps'
  properties: {
    startIpAddress: '0.0.0.0'
    endIpAddress: '0.0.0.0'
  }
}

// Allow-list Postgres extensions so migrations can `CREATE EXTENSION`.
// On Azure Flexible Server, extensions must be added to the azure.extensions
// server parameter before they can be created (pgvector powers the knowledge
// base — migration 138 fails without this). azure.extensions is a dynamic
// parameter, so no server restart is required.
resource extensionsConfig 'Microsoft.DBforPostgreSQL/flexibleServers/configurations@2024-08-01' = {
  parent: server
  name: 'azure.extensions'
  properties: {
    value: allowedExtensions
    source: 'user-override'
  }
}

// ── PgBouncer ────────────────────────────────────────────────────────────────
// Collapses the backend's client connections (pool x replicas) onto a small,
// bounded set of real Postgres backends. That matters more than the connection
// cap does: a 2-vCore server cannot usefully run 200 concurrent backends.
//
// Transaction pooling is incompatible with server-side named prepared
// statements. The app is already compatible by construction — it runs
// statement_cache_size=0 and prepared_statement_cache_size=0 because tables get
// DDL at runtime (see backend/app/db/session.py).
//
// Two constraints:
//  - Burstable has no PgBouncer at all, so this is gated on tier. Dev stays on
//    direct connections with a capped SQLAlchemy pool instead.
//  - Toggling pgbouncer.enabled RESTARTS the server. Deploy it in a window.
//
// Clients must then connect on port 6432 rather than 5432.
var pgBouncerActive = enablePgBouncer && tier != 'Burstable'

resource pgBouncerEnabled 'Microsoft.DBforPostgreSQL/flexibleServers/configurations@2024-08-01' = if (pgBouncerActive) {
  parent: server
  name: 'pgbouncer.enabled'
  properties: {
    value: 'true'
    source: 'user-override'
  }
}

resource pgBouncerPoolMode 'Microsoft.DBforPostgreSQL/flexibleServers/configurations@2024-08-01' = if (pgBouncerActive) {
  parent: server
  name: 'pgbouncer.pool_mode'
  properties: {
    value: 'transaction'
    source: 'user-override'
  }
  dependsOn: [pgBouncerEnabled]
}

resource pgBouncerDefaultPoolSize 'Microsoft.DBforPostgreSQL/flexibleServers/configurations@2024-08-01' = if (pgBouncerActive) {
  parent: server
  name: 'pgbouncer.default_pool_size'
  properties: {
    value: string(pgBouncerPoolSize)
    source: 'user-override'
  }
  dependsOn: [pgBouncerPoolMode]
}

resource pgBouncerMaxClient 'Microsoft.DBforPostgreSQL/flexibleServers/configurations@2024-08-01' = if (pgBouncerActive) {
  parent: server
  name: 'pgbouncer.max_client_conn'
  properties: {
    value: string(pgBouncerMaxClientConn)
    source: 'user-override'
  }
  dependsOn: [pgBouncerDefaultPoolSize]
}

resource database 'Microsoft.DBforPostgreSQL/flexibleServers/databases@2024-08-01' = {
  parent: server
  name: databaseName
  properties: {
    charset: 'UTF8'
    collation: 'en_US.utf8'
  }
}

output id string = server.id
output name string = server.name
output fullyQualifiedDomainName string = server.properties.fullyQualifiedDomainName
output databaseName string = database.name
@description('Port clients should connect on: 6432 when PgBouncer is active, else 5432.')
output port int = pgBouncerActive ? 6432 : 5432
output pgBouncerActive bool = pgBouncerActive
