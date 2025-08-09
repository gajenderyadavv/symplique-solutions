param location string = resourceGroup().location
param envName string = 'prod'

var cosmosAccountName = 'cosmos-billing-archiver-${envName}'
var dbName = 'Billing'
var hotContainerName = 'billing_hot'
var indexContainerName = 'archive_index'
var storageAccountName = 'stbillingarch${uniqueString(resourceGroup().id)}'
var archiveContainerName = 'billing-archive'
var functionAppName = 'fa-billing-archiver-${envName}'

resource cosmos 'Microsoft.DocumentDB/databaseAccounts@2024-05-15' = {
  name: cosmosAccountName
  location: location
  kind: 'GlobalDocumentDB'
  properties: {
    databaseAccountOfferType: 'Standard'
    locations: [
      {
        locationName: location
        failoverPriority: 0
        isZoneRedundant: false
      }
    ]
    enableFreeTier: false
    consistencyPolicy: {
      defaultConsistencyLevel: 'Session'
    }
    backupPolicy: {
      type: 'Periodic'
      periodicModeProperties: {
        backupIntervalInMinutes: 240
        backupRetentionIntervalInHours: 8
        backupStorageRedundancy: 'LocallyRedundant'
      }
    }
  }
}

resource cosmosDb 'Microsoft.DocumentDB/databaseAccounts/sqlDatabases@2024-05-15' = {
  name: '${cosmos.name}/${dbName}'
  properties: {
    resource: {
      id: dbName
    }
  }
  dependsOn: [ cosmos ]
}

resource hot 'Microsoft.DocumentDB/databaseAccounts/sqlDatabases/containers@2024-05-15' = {
  name: '${cosmos.name}/${dbName}/${hotContainerName}'
  properties: {
    options: {
      autoscaleSettings: {
        maxThroughput: 4000
      }
    }
    resource: {
      id: hotContainerName
      partitionKey: {
        paths: ['/customerId']
        kind: 'Hash'
      }
      indexingPolicy: {
        indexingMode: 'consistent'
      }
    }
  }
  dependsOn: [ cosmosDb ]
}

resource idx 'Microsoft.DocumentDB/databaseAccounts/sqlDatabases/containers@2024-05-15' = {
  name: '${cosmos.name}/${dbName}/${indexContainerName}'
  properties: {
    options: {
      throughput: 400
    }
    resource: {
      id: indexContainerName
      partitionKey: {
        paths: ['/pk']
        kind: 'Hash'
      }
      indexingPolicy: {
        indexingMode: 'consistent'
        includedPaths: [
          { path: '/id/?' }
          { path: '/pk/?' }
          { path: '/createdAt/?' }
        ]
        excludedPaths: [
          { path: '/*' }
        ]
      }
    }
  }
  dependsOn: [ cosmosDb ]
}

resource st 'Microsoft.Storage/storageAccounts@2023-01-01' = {
  name: storageAccountName
  location: location
  kind: 'StorageV2'
  sku: { name: 'Standard_LRS' }
  properties: {
    allowBlobPublicAccess: false
    minimumTlsVersion: 'TLS1_2'
    accessTier: 'Hot'
    supportsHttpsTrafficOnly: true
  }
}

resource blobCont 'Microsoft.Storage/storageAccounts/blobServices/containers@2023-01-01' = {
  name: '${st.name}/default/${archiveContainerName}'
  properties: {
    publicAccess: 'None'
  }
  dependsOn: [ st ]
}

resource plan 'Microsoft.Web/serverfarms@2023-12-01' = {
  name: 'plan-${envName}'
  location: location
  sku: {
    name: 'Y1'
    tier: 'Dynamic'
  }
}

resource func 'Microsoft.Web/sites@2023-12-01' = {
  name: functionAppName
  location: location
  kind: 'functionapp,linux'
  properties: {
    httpsOnly: true
    serverFarmId: plan.id
    siteConfig: {
      linuxFxVersion: 'Python|3.11'
      appSettings: [
        { name: 'AzureWebJobsStorage', value: st.properties.primaryEndpoints.blob }
        { name: 'FUNCTIONS_WORKER_RUNTIME', value: 'python' }
        { name: 'COSMOS_URI', value: 'https://${cosmos.name}.documents.azure.com:443/' }
        { name: 'COSMOS_DB', value: dbName }
        { name: 'HOT_CONTAINER', value: hotContainerName }
        { name: 'INDEX_CONTAINER', value: indexContainerName }
        { name: 'STORAGE_ACCOUNT', value: st.name }
        { name: 'ARCHIVE_CONTAINER', value: archiveContainerName }
        { name: 'OLDER_THAN_DAYS', value: '90' }
      ]
    }
  }
  identity: {
    type: 'SystemAssigned'
  }
  dependsOn: [ plan, st, hot, idx ]
}

resource blobRole 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(func.id, 'blob-data-reader')
  scope: st
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', '2a2b9908-6ea1-4ae2-8e65-a410df84e7d1') // Storage Blob Data Reader
    principalId: func.identity.principalId
    principalType: 'ServicePrincipal'
  }
}