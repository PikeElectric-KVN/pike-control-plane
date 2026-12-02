// Azure Storage account + blob container for file/SVG attachments.
//
// The app (AzureBlobBackend) authenticates with a connection string that
// carries an AccountKey, and uses that key to mint short-lived READ SAS URLs
// the browser loads directly (an <img>/fetch can't carry the app JWT). That
// drives the security shape below:
//   • allowSharedKeyAccess: true   — required to build the connection string
//                                     and to sign SAS URLs with the account key
//   • allowBlobPublicAccess: false — blobs are private; reads go through SAS
//   • container publicAccess: None — never anonymously listable/readable
//   • CORS on the blob service     — so the SPA can fetch SAS URLs cross-origin
//                                     (frontend domain → *.blob.core.windows.net)

param name string
param location string
param tags object

@description('Blob container that attachments are uploaded to. Matches PLATFORM_AZURE_STORAGE_CONTAINER / the per-app azure_blob integration metadata.container.')
param containerName string = 'attachments'

@description('Storage SKU. prod: GRS (geo-redundant), dev: LRS (locally-redundant).')
@allowed([
  'Standard_LRS'
  'Standard_GRS'
  'Standard_ZRS'
  'Standard_RAGRS'
])
param skuName string = 'Standard_LRS'

@description('Origins allowed to read SAS-signed blobs from the browser (the frontend URL). Use ["*"] only for local/dev.')
param allowedCorsOrigins array

@description('Days to retain soft-deleted blobs (accidental-delete recovery).')
param blobSoftDeleteDays int = 7

resource storage 'Microsoft.Storage/storageAccounts@2023-05-01' = {
  name: name
  location: location
  tags: tags
  sku: {
    name: skuName
  }
  kind: 'StorageV2'
  properties: {
    accessTier: 'Hot'
    supportsHttpsTrafficOnly: true
    minimumTlsVersion: 'TLS1_2'
    allowBlobPublicAccess: false
    allowSharedKeyAccess: true
    publicNetworkAccess: 'Enabled'
    networkAcls: {
      defaultAction: 'Allow'
      bypass: 'AzureServices'
    }
  }
}

resource blobService 'Microsoft.Storage/storageAccounts/blobServices@2023-05-01' = {
  parent: storage
  name: 'default'
  properties: {
    cors: {
      corsRules: [
        {
          allowedOrigins: allowedCorsOrigins
          allowedMethods: ['GET', 'HEAD', 'OPTIONS']
          allowedHeaders: ['*']
          exposedHeaders: ['*']
          maxAgeInSeconds: 3600
        }
      ]
    }
    deleteRetentionPolicy: {
      enabled: true
      days: blobSoftDeleteDays
    }
  }
}

resource container 'Microsoft.Storage/storageAccounts/blobServices/containers@2023-05-01' = {
  parent: blobService
  name: containerName
  properties: {
    publicAccess: 'None'
  }
}

var accountKey = storage.listKeys().keys[0].value

output name string = storage.name
output blobEndpoint string = storage.properties.primaryEndpoints.blob
output containerName string = container.name
// Connection string the backend / per-app integration consumes. Carries the
// account key so the app can mint SAS read URLs. Treat as a secret — it is fed
// straight into the backend Container App secret, never into a main.bicep output.
output connectionString string = 'DefaultEndpointsProtocol=https;AccountName=${storage.name};AccountKey=${accountKey};EndpointSuffix=${environment().suffixes.storage}'
