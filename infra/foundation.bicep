import { GlobalInputs, EnvironmentType, classificationTags, resolveProfile } from './_types.bicep'
import { ResourceGroupInputs } from './modules/_types.bicep'

targetScope = 'subscription'

param location string
param baseName string
param environment EnvironmentType
param resourceGroupName string
param developerPrincipalObjectId string
param deploymentPrincipalObjectId string = ''
param enablePostgres bool = false
param enablePostgresPrivateEndpoint bool = false
param enableKeyVaultPrivateEndpoint bool = false
param enableDevSyntheticUsers bool = false

var profile = resolveProfile(environment)
var devSyntheticGuard = enableDevSyntheticUsers && environment != 'dev'
  ? fail('enableDevSyntheticUsers is only allowed for the dev disposable/synthetic profile.')
  : ''
var devSyntheticSuffix = take(devSyntheticGuard, 0)
var devPrivateFlag = environment == 'dev' && (enablePostgresPrivateEndpoint || enableKeyVaultPrivateEndpoint)
var postgresPrivateEndpointWithoutPostgres = enablePostgresPrivateEndpoint && !enablePostgres
var profileGuard = devPrivateFlag
  ? fail('The dev profile disables VNet/private endpoints; remove private endpoint overrides or select staging/prod.')
  : postgresPrivateEndpointWithoutPostgres ? fail('enablePostgresPrivateEndpoint requires enablePostgres.') : ''
// Consume the guard without changing deployment names so lint sees it used.
var guardSuffix = take(profileGuard, 0)

var globalInputs GlobalInputs = {
  cosmosAccountName: ''
  cosmosDatabase: ''
  keyVaultName: ''
  location: location
  baseName: baseName
  environment: environment
  postgresClientIp: ''
  developerPrincipalObjectId: environment != 'dev' ? '' : developerPrincipalObjectId
  keys: { postgres: '' }
}

var tags = classificationTags(baseName, environment)
var inputs ResourceGroupInputs = { global: globalInputs, resourceGroupName: resourceGroupName, tags: tags }

resource rg 'Microsoft.Resources/resourceGroups@2025-04-01' existing = { name: resourceGroupName }

module network './modules/network.bicep' = if (profile.networkEnabled) {
  name: '${deployment().name}${guardSuffix}-network'
  scope: rg
  params: {
    inputs: inputs
    enablePostgres: enablePostgres
    enablePostgresPrivateEndpoint: enablePostgresPrivateEndpoint
    enableKeyVaultPrivateEndpoint: enableKeyVaultPrivateEndpoint
  }
}

module identity './modules/identity.bicep' = {
  name: '${deployment().name}${devSyntheticSuffix}-identity'
  scope: rg
  params: { inputs: inputs }
}

module storage './modules/storage.bicep' = {
  name: '${deployment().name}-storage'
  scope: rg
  params: {
    inputs: inputs
    deploymentPrincipalObjectId: environment != 'dev' ? deploymentPrincipalObjectId : ''
    softDeleteRetentionDays: profile.storageSoftDeleteRetentionDays
    derivedCoolAfterDays: profile.derivedCoolAfterDays
    derivedColdAfterDays: profile.derivedColdAfterDays
    tempUploadsRetentionDays: profile.tempUploadsRetentionDays
  }
}

module monitoring './modules/monitor.bicep' = {
  name: '${deployment().name}-monitoring'
  scope: rg
  params: {
    inputs: inputs
    dailyIngestionCapGb: 1
    retentionInDays: profile.monitoringRetentionDays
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
// The dev profile still emits these output keys explicitly as empty strings so
// dependent templates and the CLI can treat absence/empty consistently.
output vnetId string = profile.networkEnabled ? network!.outputs.vnetId : ''
output vnetName string = profile.networkEnabled ? network!.outputs.vnetName : ''
output privateEndpointsSubnetId string = profile.networkEnabled ? network!.outputs.privateEndpointsSubnetId : ''
output coreFunctionsSubnetId string = profile.networkEnabled ? network!.outputs.coreFunctionsSubnetId : ''
output bffFunctionsSubnetId string = profile.networkEnabled ? network!.outputs.bffFunctionsSubnetId : ''
output cosmosPrivateDnsZoneId string = profile.networkEnabled ? network!.outputs.cosmosPrivateDnsZoneId : ''
output postgresPrivateDnsZoneId string = profile.networkEnabled ? network!.outputs.postgresPrivateDnsZoneId : ''
output keyVaultPrivateDnsZoneId string = profile.networkEnabled ? network!.outputs.keyVaultPrivateDnsZoneId : ''
