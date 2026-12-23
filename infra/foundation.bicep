import { GlobalInputs, EnvironmentType } from './_types.bicep'
import { ResourceGroupInputs } from './modules/_types.bicep'

targetScope = 'subscription'

param location string
param baseName string
param environment EnvironmentType
param resourceGroupName string
param sharedResourceGroupName string
param acrName string
@allowed(['acr', 'ghcr'])
param registryType string = 'ghcr'
param developerPrincipalObjectId string
param containerImage string = 'mcr.microsoft.com/azuredocs/containerapps-helloworld:latest'
param enablePostgres bool = false
param enablePostgresPrivateEndpoint bool = false
param enableKeyVaultPrivateEndpoint bool = false

var globalInputs GlobalInputs = {
  acrName: acrName
  cosmosAccountName: ''
  cosmosDatabase: ''
  keyVaultName: ''
  mode: 'all'
  location: location
  baseName: baseName
  environment: environment
  containerImage: containerImage
  postgresClientIp: ''
  developerPrincipalObjectId: environment != 'dev' ? '' : developerPrincipalObjectId
  keys: { postgres: '' }
}

var tags = {
  Environment: environment
  BaseName: baseName
  Lifecycle: environment == 'dev' ? 'disposable' : 'persistent'
  DataClass: environment == 'dev' ? 'synthetic' : 'family'
}
var inputs ResourceGroupInputs = { global: globalInputs, resourceGroupName: resourceGroupName, tags: tags }

resource rg 'Microsoft.Resources/resourceGroups@2025-04-01' existing = { name: resourceGroupName }

module network './modules/network.bicep' = {
  name: '${deployment().name}-network'
  scope: rg
  params: {
    inputs: inputs
    enablePostgres: enablePostgres
    enablePostgresPrivateEndpoint: enablePostgresPrivateEndpoint
    enableKeyVaultPrivateEndpoint: enableKeyVaultPrivateEndpoint
  }
}

module identity './modules/identity.bicep' = {
  name: '${deployment().name}-identity'
  scope: rg
  params: { inputs: inputs }
}

module acrPull './modules/acr-pull.bicep' = if (registryType == 'acr') {
  name: '${deployment().name}-acr-pull'
  scope: resourceGroup(sharedResourceGroupName)
  params: { acrName: acrName, identityPrincipalId: identity.outputs.principalId }
}

module storage './modules/storage.bicep' = {
  name: '${deployment().name}-storage'
  scope: rg
  params: {
    inputs: inputs
    softDeleteRetentionDays: 30
    derivedCoolAfterDays: environment == 'dev' ? 7 : 30
    derivedColdAfterDays: environment == 'dev' ? 30 : 180
    tempUploadsRetentionDays: environment == 'dev' ? 1 : 7
  }
}

module monitoring './modules/monitor.bicep' = {
  name: '${deployment().name}-monitoring'
  scope: rg
  params: {
    inputs: inputs
    dailyIngestionCapGb: 1
    retentionInDays: environment == 'dev' ? 30 : 90
  }
}

module appInsights './modules/appinsights.bicep' = {
  name: '${deployment().name}-appinsights'
  scope: rg
  params: { inputs: inputs, workspaceId: monitoring.outputs.workspaceId }
}

module workbook './modules/workbook.bicep' = {
  name: '${deployment().name}-workbook'
  scope: rg
  params: { inputs: inputs, appInsightsId: appInsights.outputs.id }
}

output identityId string = identity.outputs.id
output identityClientId string = identity.outputs.clientId
output identityPrincipalId string = identity.outputs.principalId
output storageAccountName string = storage.outputs.storageAccountName
output storageAccountId string = storage.outputs.storageAccountId
output deploymentContainerName string = storage.outputs.deploymentContainerName
output bffDeploymentContainerName string = storage.outputs.bffDeploymentContainerName
output dlqContainerName string = storage.outputs.dlqContainerName
output messagingQueueNamesCsv string = storage.outputs.messagingQueueNamesCsv
output poisonQueueNamesCsv string = join(storage.outputs.poisonQueueNames, ',')
output monitorCustomerId string = monitoring.outputs.customerId
output monitorWorkspaceId string = monitoring.outputs.workspaceId
output monitorApiVersion string = monitoring.outputs.apiVersion
output appInsightsConnectionString string = appInsights.outputs.connectionString
output appInsightsId string = appInsights.outputs.id
output workbookId string = workbook.outputs.id
output vnetId string = network.outputs.vnetId
output vnetName string = network.outputs.vnetName
output containerAppsSubnetId string = network.outputs.containerAppsSubnetId
output privateEndpointsSubnetId string = network.outputs.privateEndpointsSubnetId
output coreFunctionsSubnetId string = network.outputs.coreFunctionsSubnetId
output bffFunctionsSubnetId string = network.outputs.bffFunctionsSubnetId
output cosmosPrivateDnsZoneId string = network.outputs.cosmosPrivateDnsZoneId
output postgresPrivateDnsZoneId string = network.outputs.postgresPrivateDnsZoneId
output keyVaultPrivateDnsZoneId string = network.outputs.keyVaultPrivateDnsZoneId
