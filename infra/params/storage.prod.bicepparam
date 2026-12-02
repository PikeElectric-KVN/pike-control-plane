// Standalone deploy of JUST the blob storage account + container for PRODUCTION
// (no Container Apps / Postgres). Deploy with:
//   az deployment group create -g <rg> --parameters infra/params/storage.prod.bicepparam
// Apps point at this account under App Settings > Integrations > Azure Blob
// Storage. Do NOT also set deployStorage=true in parameters.prod.bicepparam.
using '../modules/storageAccount.bicep'

// Storage account name: 3–24 chars, lowercase letters + digits only, and
// GLOBALLY unique across Azure. Change the suffix until it's free.
param name = 'pikecpattachprod01'

// Keep in line with parameters.prod.bicepparam.
param location = 'eastus2'

param tags = {
  application: 'pikecontrolplane'
  environment: 'prod'
  managedBy: 'bicep'
}

param containerName = 'attachments'

// Geo-redundant storage for prod.
param skuName = 'Standard_GRS'

// Only the production frontend origin may read SAS-signed blobs from the
// browser. Must match the custom domain bound to the frontend Container App.
param allowedCorsOrigins = ['https://kbase.pike.com']
