// Standalone deploy of JUST the blob storage account + container (no Container
// Apps / Postgres). Deploy with:
//   az deployment group create -g <rg> --parameters infra/params/storage.bicepparam
using '../modules/storageAccount.bicep'

// Storage account name: 3–24 chars, lowercase letters + digits only, and
// GLOBALLY unique across Azure. Change the suffix until it's free.
param name = 'pikecpattachdev01'

param location = 'eastus2'

param tags = {
  application: 'pikecontrolplane'
  environment: 'dev'
  managedBy: 'bicep'
}

param containerName = 'attachments'

// dev: LRS. For prod use 'Standard_GRS'.
param skuName = 'Standard_LRS'

// Origins allowed to read SAS-signed blobs from the browser. Use your deployed
// frontend origin in prod, e.g. ['https://pikecontrolplane-prod-frontend.<region>.azurecontainerapps.io'].
// '*' is fine for local/dev testing.
param allowedCorsOrigins = ['*']
