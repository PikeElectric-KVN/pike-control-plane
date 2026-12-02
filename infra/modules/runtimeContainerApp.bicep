// Pike Workflow Runtime — standalone Container App.
// Runs the queue-polling runtime process (backend/app/runtime_package/main.py) as a dedicated
// container separate from the backend web server.
// No inbound HTTP — this is a pure background worker (minReplicas: 1, no ingress).

param name string
param location string
param tags object
param containerAppsEnvironmentId string
param containerRegistryLoginServer string
param containerRegistryAdminUsername string

@secure()
param containerRegistryAdminPassword string

@description('Docker image tag for the runtime container (pike-runtime image, built from runtime/Dockerfile by the deploy workflows)')
param imageTag string = 'latest'

@secure()
@description('Runtime API key — generated from the Runtimes admin page (pk_rt_...)')
param runtimeKey string

@description('Backend API base URL — e.g. https://pike-prod-backend.azurecontainerapps.io/api/v1')
param backendApiUrl string

@description('Minimum replicas (usually 1 — always keep one worker alive)')
param minReplicas int = 1

@description('Maximum replicas — scale out to handle high queue depth')
param maxReplicas int = 3

@description('vCPU per replica')
param cpu string = '0.5'

@description('Memory per replica')
param memory string = '1Gi'

@description('Seconds between queue polls')
param pollInterval int = 2

@description('Jobs claimed per poll cycle')
param batchSize int = 10

resource runtimeApp 'Microsoft.App/containerApps@2023-05-01' = {
  name: name
  location: location
  tags: tags
  properties: {
    environmentId: containerAppsEnvironmentId
    configuration: {
      activeRevisionsMode: 'Single'
      // No ingress — this is a background worker only
      registries: [
        {
          server: containerRegistryLoginServer
          username: containerRegistryAdminUsername
          passwordSecretRef: 'acr-password'
        }
      ]
      secrets: [
        { name: 'acr-password',   value: containerRegistryAdminPassword }
        { name: 'runtime-key',    value: runtimeKey }
      ]
    }
    template: {
      containers: [
        {
          name: 'runtime'
          image: '${containerRegistryLoginServer}/pike-runtime:${imageTag}'
          resources: {
            cpu: json(cpu)
            memory: memory
          }
          env: [
            { name: 'PIKE_RUNTIME_KEY',   secretRef: 'runtime-key'  }
            { name: 'PIKE_API_URL',       value: backendApiUrl       }
            { name: 'POLL_INTERVAL',      value: string(pollInterval) }
            { name: 'BATCH_SIZE',         value: string(batchSize)   }
            { name: 'PYTHONUNBUFFERED',   value: '1'                 }
          ]
          // Health: runtime sends heartbeats to backend, container stays alive
          // while the Python loop is running — no HTTP liveness probe needed.
        }
      ]
      scale: {
        minReplicas: minReplicas
        maxReplicas: maxReplicas
        // Scale on queue depth: add replicas when jobs accumulate.
        // (Requires Azure Monitor custom metrics or KEDA — use CPU as proxy here.)
        rules: [
          {
            name: 'cpu-scale'
            custom: {
              type: 'cpu'
              metadata: {
                type: 'Utilization'
                value: '70'
              }
            }
          }
        ]
      }
    }
  }
}

output runtimeAppFqdn string = runtimeApp.properties.configuration.?ingress.?fqdn ?? ''
output runtimeAppId string = runtimeApp.id
