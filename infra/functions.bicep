import { GlobalInputs, EnvironmentType, classificationTags, resolveProfile } from './_types.bicep'
import { ResourceGroupInputs } from './modules/_types.bicep'

targetScope = 'subscription'

param location string
param baseName string
param environment EnvironmentType
param resourceGroupName string
param storageAccountName string
param deploymentContainerName string
param bffDeploymentContainerName string = 'bff-deployment'
param cosmosAccountEndpoint string
param cosmosDatabase string
param identityId string
param identityClientId string
param appInsightsConnectionString string
param corsAllowedOrigins string = ''
param keyVaultUri string
param postgresConnKey string
param enablePostgres bool = false
param eventGridDomainEndpoint string = ''
param coreFunctionsSubnetId string = ''
param bffFunctionsSubnetId string = ''
param enableDevSyntheticUsers bool = false

var profile = resolveProfile(environment)
var privateProfile = profile.privateNetworkingRequired
var devProfile = environment == 'dev'
var devNetworkOverride = devProfile && (!empty(coreFunctionsSubnetId) || !empty(bffFunctionsSubnetId))
var missingNetworkIntegration = privateProfile && (empty(coreFunctionsSubnetId) || empty(bffFunctionsSubnetId))
var networkGuard = devNetworkOverride
  ? fail('Dev profile must not integrate Function Apps with a VNet subnet.')
  : missingNetworkIntegration
      ? fail('Private profiles require core and BFF Function subnet IDs for VNet integration.')
      : ''
var guardSuffix = take(networkGuard, 0)
var devSyntheticGuard = enableDevSyntheticUsers && !devProfile
  ? fail('enableDevSyntheticUsers is only allowed for the dev disposable/synthetic profile.')
  : ''
var devSyntheticSuffix = take(devSyntheticGuard, 0)

var globalInputs GlobalInputs = {
  cosmosAccountName: ''
  cosmosDatabase: ''
  keyVaultName: ''
  location: location
  baseName: baseName
  environment: environment
  postgresClientIp: ''
  developerPrincipalObjectId: ''
  keys: { postgres: '' }
}
var tags = classificationTags(baseName, environment)
var inputs ResourceGroupInputs = { global: globalInputs, resourceGroupName: resourceGroupName, tags: tags }

resource rg 'Microsoft.Resources/resourceGroups@2025-04-01' existing = { name: resourceGroupName }

module coreFunctions './modules/functions.bicep' = {
  name: '${deployment().name}${guardSuffix}${devSyntheticSuffix}-core'
  scope: rg
  params: {
    inputs: inputs
    storageAccountName: storageAccountName
    deploymentContainerName: deploymentContainerName
    cosmosAccountEndpoint: cosmosAccountEndpoint
    cosmosDatabase: cosmosDatabase
    identityClientId: identityClientId
    identityId: identityId
    appInsightsConnectionString: appInsightsConnectionString
    corsAllowedOrigins: corsAllowedOrigins
    keyVaultUri: keyVaultUri
    postgresConnKey: postgresConnKey
    enablePostgres: enablePostgres
    eventGridDomainEndpoint: eventGridDomainEndpoint
    functionsSubnetId: privateProfile ? coreFunctionsSubnetId : ''
    enableDevSyntheticUsers: enableDevSyntheticUsers
  }
}

module bffFunction './modules/bff-function.bicep' = {
  name: '${deployment().name}${guardSuffix}${devSyntheticSuffix}-bff'
  scope: rg
  params: {
    inputs: inputs
    storageAccountName: storageAccountName
    deploymentContainerName: bffDeploymentContainerName
    cosmosAccountEndpoint: cosmosAccountEndpoint
    cosmosDatabase: cosmosDatabase
    identityClientId: identityClientId
    identityId: identityId
    appInsightsConnectionString: appInsightsConnectionString
    corsAllowedOrigins: corsAllowedOrigins
    keyVaultUri: keyVaultUri
    postgresConnKey: postgresConnKey
    enablePostgres: enablePostgres
    eventGridDomainEndpoint: eventGridDomainEndpoint
    functionsSubnetId: privateProfile ? bffFunctionsSubnetId : ''
    enableDevSyntheticUsers: enableDevSyntheticUsers
  }
}

module swa './modules/swa.bicep' = {
  name: '${deployment().name}-swa'
  scope: rg
  params: {
    appInsightsConnectionString: appInsightsConnectionString
    name: 'web-${baseName}-${environment}'
    location: location
    tags: tags
  }
}

output functionAppName string = coreFunctions.outputs.appName
output functionAppFqdn string = coreFunctions.outputs.defaultHostname
output bffFunctionAppName string = bffFunction.outputs.appName
output bffFunctionAppFqdn string = bffFunction.outputs.defaultHostname
output webAppUrl string = swa.outputs.appUrl
