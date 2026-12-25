import { ResourceGroupInputs } from './_types.bicep'

targetScope = 'resourceGroup'

param inputs ResourceGroupInputs
param storageAccountName string
param deploymentContainerName string = 'bff-deployment'
param identityClientId string
param identityId string
param cosmosAccountEndpoint string
param cosmosDatabase string
param appInsightsConnectionString string = ''
param corsAllowedOrigins string = ''
param keyVaultUri string
param postgresConnKey string
param enablePostgres bool = false
param eventGridDomainEndpoint string = ''
param functionsSubnetId string = ''
param enableDevSyntheticUsers bool = false

var devSyntheticGuard = enableDevSyntheticUsers && inputs.global.environment != 'dev'
  ? fail('enableDevSyntheticUsers is only allowed for the dev disposable/synthetic profile.')
  : ''
var devSyntheticSuffix = take(devSyntheticGuard, 0)
var devSyntheticEnabled = inputs.global.environment == 'dev' && enableDevSyntheticUsers

var planName = 'plan-bff-${inputs.global.baseName}-${inputs.global.environment}'
var appName = 'bff-${inputs.global.baseName}-${inputs.global.environment}'

var baseAppSettings = [
  { name: 'AzureWebJobsStorage__accountName', value: storageAccountName }
  { name: 'AzureWebJobsStorage__credential', value: 'managedidentity' }
  { name: 'AzureWebJobsStorage__clientId', value: identityClientId }
  { name: 'CosmosDBConnection__accountEndpoint', value: cosmosAccountEndpoint }
  { name: 'CosmosDBConnection__credential', value: 'managedidentity' }
  { name: 'CosmosDBConnection__clientId', value: identityClientId }
  { name: 'CosmosDB_name', value: cosmosDatabase }
  { name: 'AZURE_CLIENT_ID', value: identityClientId }
  { name: 'FUNCTIONS_WORKER_RUNTIME', value: 'python' }
  { name: 'OTEL_SERVICE_NAME', value: 'memorywell-bff' }
  { name: 'DEPLOYMENT_ENVIRONMENT', value: inputs.global.environment }
  { name: 'OTEL_TRACES_SAMPLER_ARG', value: inputs.global.environment == 'dev' ? '1.0' : '0.25' }
  {
    name: 'Logging__LogLevel__Default'
    value: inputs.global.environment == 'dev' ? 'Information' : 'Warning'
  }
  { name: 'Logging__LogLevel__MemoryWell', value: 'Information' }
  { name: 'EVENT_GRID_DOMAIN_ENDPOINT', value: eventGridDomainEndpoint }
  { name: 'CORS_ALLOWED_ORIGINS', value: corsAllowedOrigins }
  { name: 'DEV_SYNTHETIC_USERS_ENABLED', value: devSyntheticEnabled ? 'true' : 'false' }
]

var postgresAppSettings = enablePostgres
  ? [
      {
        name: 'POSTGRES_CONNECTION_STRING'
        value: '@Microsoft.KeyVault(SecretUri=${keyVaultUri}secrets/${postgresConnKey})'
      }
    ]
  : []

var appInsightsAppSettings = empty(appInsightsConnectionString)
  ? []
  : [{ name: 'APPLICATIONINSIGHTS_CONNECTION_STRING', value: appInsightsConnectionString }]

// Storage role assignments for the BFF Function App's user-assigned identity.
resource storage 'Microsoft.Storage/storageAccounts@2023-01-01' existing = {
  name: storageAccountName
}

var storageBlobDataOwnerId = 'b7e6dc6d-f1e8-4753-8033-0f276bb0955b'

resource blobDataOwner 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  scope: storage
  name: guid(storage.id, identityId, storageBlobDataOwnerId)
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', storageBlobDataOwnerId)
    principalId: reference(identityId, '2024-11-30').principalId
    principalType: 'ServicePrincipal'
  }
}

resource plan 'Microsoft.Web/serverfarms@2023-12-01' = {
  name: '${take(devSyntheticSuffix, 0)}${planName}'
  location: inputs.global.location
  tags: inputs.tags
  kind: 'functionapp'
  properties: {
    reserved: true
  }
  sku: {
    name: 'FC1'
    tier: 'FlexConsumption'
  }
}

resource app 'Microsoft.Web/sites@2023-12-01' = {
  name: appName
  location: inputs.global.location
  tags: inputs.tags
  kind: 'functionapp,linux'
  identity: {
    type: 'UserAssigned'
    userAssignedIdentities: {
      '${identityId}': {}
    }
  }
  properties: {
    serverFarmId: plan.id
    httpsOnly: true
    publicNetworkAccess: 'Enabled'
    keyVaultReferenceIdentity: identityId
    virtualNetworkSubnetId: empty(functionsSubnetId) ? null : functionsSubnetId
    siteConfig: {
      minTlsVersion: '1.2'
      publicNetworkAccess: 'Enabled'
      appSettings: concat(baseAppSettings, postgresAppSettings, appInsightsAppSettings)
    }
    functionAppConfig: {
      runtime: {
        name: 'python'
        version: '3.11'
      }
      scaleAndConcurrency: {
        instanceMemoryMB: 2048
        maximumInstanceCount: 5
      }
      deployment: {
        storage: {
          type: 'blobContainer'
          value: 'https://${storageAccountName}.blob.${environment().suffixes.storage}/${deploymentContainerName}'
          authentication: {
            type: 'UserAssignedIdentity'
            userAssignedIdentityResourceId: identityId
          }
        }
      }
    }
  }
}

resource authSettings 'Microsoft.Web/sites/config@2023-12-01' = {
  parent: app
  name: 'authsettingsV2'
  properties: {
    globalValidation: {
      requireAuthentication: true
      unauthenticatedClientAction: 'Return401'
    }
    platform: {
      enabled: true
    }
  }
}

output appName string = app.name
output defaultHostname string = app.properties.defaultHostName
