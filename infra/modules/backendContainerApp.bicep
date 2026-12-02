param name string
param location string
param tags object
param containerAppsEnvironmentId string
param containerRegistryLoginServer string
param containerRegistryAdminUsername string

@secure()
param containerRegistryAdminPassword string

param imageTag string = 'latest'

@secure()
param databaseUrl string

@secure()
param secretKey string

param superAdminEmails string
param microsoftClientId string = ''
param microsoftTenantId string = 'common'
param azureKeyVaultUrl string = ''
param frontendUrl string
param backendUrl string

@description('Name of this environment in the promotion chain (Dev, QA, UAT, Prod) — shown as a badge and checked when environments link up.')
param environmentName string = ''
@description('Backend EXPOSE_ERROR_DETAIL: include exception details in API 500 responses. Keep false in prod.')
param exposeErrorDetail bool = true

@secure()
@description('Azure Storage connection string for file/SVG attachments (platform default). Empty disables the platform fallback; apps can still configure per-app.')
param storageConnectionString string = ''

@description('Blob container name for attachments (PLATFORM_AZURE_STORAGE_CONTAINER).')
param storageContainerName string = ''

@description('SQLAlchemy pool size per replica. (dbPoolSize + dbMaxOverflow) x maxReplicas must stay under the Postgres tier max-user-connections (B1ms 35, D2s_v3 844).')
param dbPoolSize int = 5

@description('SQLAlchemy overflow connections per replica, on top of dbPoolSize.')
param dbMaxOverflow int = 10

@secure()
@description('Data-plane shard DSNs as `shard0=postgresql+asyncpg://...;shard1=...`. Empty keeps a single database: the default shard maps to databaseUrl. Passed as a secret because each entry contains a password.')
param dbShardDsns string = ''

@description('Pool size per replica for each SHARD engine. Smaller than dbPoolSize: the control DB serves every metadata/RBAC read, a shard serves only the orgs on it.')
param dbShardPoolSize int = 3

@description('Overflow connections per replica for each shard engine.')
param dbShardMaxOverflow int = 5

@description('Postgres max-user-connections for the server tier (B1ms 35, D2s_v3 844). Set it to make the backend refuse to boot with a pool budget that cannot fit; 0 disables the check.')
param dbMaxUserConnections int = 0

param minReplicas int = 1
param maxReplicas int = 3
param cpu string = '0.5'
param memory string = '1Gi'
param httpConcurrency int = 50
param cpuScaleThreshold int = 70

resource containerApp 'Microsoft.App/containerApps@2023-05-01' = {
  name: name
  location: location
  tags: tags
  identity: {
    type: 'SystemAssigned'
  }
  properties: {
    environmentId: containerAppsEnvironmentId
    configuration: {
      activeRevisionsMode: 'Single'
      ingress: {
        external: true
        targetPort: 8000
        transport: 'auto'
        corsPolicy: {
          allowedOrigins: [frontendUrl]
          allowedMethods: ['GET', 'POST', 'PUT', 'PATCH', 'DELETE', 'OPTIONS']
          allowedHeaders: ['*']
          allowCredentials: true
        }
      }
      registries: [
        {
          server: containerRegistryLoginServer
          username: containerRegistryAdminUsername
          passwordSecretRef: 'registry-password'
        }
      ]
      secrets: concat([
        {
          name: 'registry-password'
          value: containerRegistryAdminPassword
        }
        {
          name: 'database-url'
          value: databaseUrl
        }
        {
          name: 'secret-key'
          value: secretKey
        }
      ], storageConnectionString != '' ? [
        {
          name: 'storage-connection-string'
          value: storageConnectionString
        }
      ] : [], dbShardDsns != '' ? [
        {
          name: 'db-shard-dsns'
          value: dbShardDsns
        }
      ] : [])
    }
    template: {
      containers: [
        {
          name: 'backend'
          image: '${containerRegistryLoginServer}/pike-backend:${imageTag}'
          resources: {
            cpu: json(cpu)
            memory: memory
          }
          env: concat([
            { name: 'DATABASE_URL', secretRef: 'database-url' }
            { name: 'SECRET_KEY', secretRef: 'secret-key' }
            { name: 'ALGORITHM', value: 'HS256' }
            { name: 'ACCESS_TOKEN_EXPIRE_MINUTES', value: '600' }
            { name: 'SUPER_ADMIN_EMAILS', value: superAdminEmails }
            { name: 'DB_POOL_SIZE', value: string(dbPoolSize) }
            { name: 'DB_MAX_OVERFLOW', value: string(dbMaxOverflow) }
            { name: 'DB_SHARD_POOL_SIZE', value: string(dbShardPoolSize) }
            { name: 'DB_SHARD_MAX_OVERFLOW', value: string(dbShardMaxOverflow) }
            { name: 'DB_MAX_USER_CONNECTIONS', value: string(dbMaxUserConnections) }
            // The backend's startup budget check multiplies pools by this, so it
            // must track maxReplicas above — a stale value checks the wrong number.
            { name: 'BACKEND_MAX_REPLICAS', value: string(maxReplicas) }
            { name: 'MICROSOFT_CLIENT_ID', value: microsoftClientId }
            { name: 'MICROSOFT_TENANT_ID', value: microsoftTenantId }
            { name: 'BACKEND_URL', value: backendUrl }
            { name: 'FRONTEND_URL', value: frontendUrl }
            { name: 'AZURE_KEYVAULT_URL', value: azureKeyVaultUrl }
            { name: 'EXPOSE_ERROR_DETAIL', value: exposeErrorDetail ? 'true' : 'false' }
            { name: 'ENVIRONMENT_NAME', value: environmentName }
          ], storageConnectionString != '' ? [
            { name: 'PLATFORM_AZURE_STORAGE_CONNECTION_STRING', secretRef: 'storage-connection-string' }
            { name: 'PLATFORM_AZURE_STORAGE_CONTAINER', value: storageContainerName }
          ] : [], dbShardDsns != '' ? [
            { name: 'DB_SHARD_DSNS', secretRef: 'db-shard-dsns' }
          ] : [])
          probes: [
            {
              type: 'Startup'
              httpGet: {
                path: '/health'
                port: 8000
              }
              initialDelaySeconds: 10
              periodSeconds: 10
              failureThreshold: 30  // 10 + 30×10 = 310s for migrations + startup
            }
            {
              type: 'Liveness'
              httpGet: {
                path: '/health'
                port: 8000
              }
              initialDelaySeconds: 0
              periodSeconds: 30
              failureThreshold: 3
            }
            {
              type: 'Readiness'
              httpGet: {
                path: '/health'
                port: 8000
              }
              initialDelaySeconds: 0
              periodSeconds: 10
              failureThreshold: 3
            }
          ]
        }
      ]
      scale: {
        minReplicas: minReplicas
        maxReplicas: maxReplicas
        rules: [
          {
            name: 'http-scaling'
            http: {
              metadata: {
                concurrentRequests: string(httpConcurrency)
              }
            }
          }
          {
            name: 'cpu-scaling'
            custom: {
              type: 'cpu'
              metadata: {
                type: 'Utilization'
                value: string(cpuScaleThreshold)
              }
            }
          }
        ]
      }
    }
  }
}

output fqdn string = containerApp.properties.configuration.ingress.fqdn
output url string = 'https://${containerApp.properties.configuration.ingress.fqdn}'
output principalId string = containerApp.identity.principalId
