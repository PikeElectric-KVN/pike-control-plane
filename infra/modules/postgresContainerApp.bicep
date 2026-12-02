// PostgreSQL 16 running as an internal Container App.
//
// Storage: EmptyDir (ephemeral). Data is lost on container restart.
// This avoids Azure Files SMB permission issues (chmod/chown not supported on SMB),
// which cause postgres initdb to fail with "Operation not permitted".
//
// ⚠ Scale is fixed at minReplicas = maxReplicas = 1.
// ⚠ Data is NOT persisted across container restarts — acceptable for dev/staging.
//   For production, switch to modules/postgresFlexibleServer.bicep.
//
// Recommended for: dev / staging.

param name string
param location string
param tags object

param containerAppsEnvironmentId string
param containerAppsEnvironmentName string

param postgresUser string = 'pikeadmin'

@secure()
param postgresPassword string

param postgresDb string = 'pikedb'

// ── PostgreSQL Container App (internal TCP) ───────────────────────────────────
resource containerApp 'Microsoft.App/containerApps@2023-05-01' = {
  name: name
  location: location
  tags: tags
  properties: {
    environmentId: containerAppsEnvironmentId
    configuration: {
      activeRevisionsMode: 'Single'
      ingress: {
        external: false
        transport: 'tcp'
        targetPort: 5432
        exposedPort: 5432
      }
      secrets: [
        {
          name: 'postgres-password'
          value: postgresPassword
        }
      ]
    }
    template: {
      volumes: [
        {
          name: 'postgres-data'
          storageType: 'EmptyDir'
        }
      ]
      containers: [
        {
          name: 'postgres'
          image: 'postgres:16-alpine'
          resources: {
            cpu: json('0.5')
            memory: '1Gi'
          }
          env: [
            { name: 'POSTGRES_USER', value: postgresUser }
            { name: 'POSTGRES_PASSWORD', secretRef: 'postgres-password' }
            { name: 'POSTGRES_DB', value: postgresDb }
          ]
          volumeMounts: [
            {
              volumeName: 'postgres-data'
              mountPath: '/var/lib/postgresql/data'
            }
          ]
        }
      ]
      scale: {
        minReplicas: 1
        maxReplicas: 1
      }
    }
  }
}

resource existingEnv 'Microsoft.App/managedEnvironments@2023-05-01' existing = {
  name: containerAppsEnvironmentName
}

output id string = containerApp.id
output name string = containerApp.name
output internalHostname string = '${name}.internal.${existingEnv.properties.defaultDomain}'
