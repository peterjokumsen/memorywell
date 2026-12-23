import { GlobalInputs, EnvironmentType } from './_types.bicep'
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
var tags = {
  Environment: environment
  BaseName: baseName
  Lifecycle: environment == 'dev' ? 'disposable' : 'persistent'
  DataClass: environment == 'dev' ? 'synthetic' : 'family'
}
var inputs ResourceGroupInputs = { global: globalInputs, resourceGroupName: resourceGroupName, tags: tags }

resource rg 'Microsoft.Resources/resourceGroups@2025-04-01' existing = { name: resourceGroupName }

module coreFunctions './modules/functions.bicep' = {
  name: '${deployment().name}-core'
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
    functionsSubnetId: coreFunctionsSubnetId
  }
}

module bffFunction './modules/bff-function.bicep' = {
  name: '${deployment().name}-bff'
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
    functionsSubnetId: bffFunctionsSubnetId
  }
}

module swa './modules/swa.bicep' = {
  name: '${deployment().name}-swa'
  scope: rg
  params: {
    appInsightsConnectionString: appInsightsConnectionString
    name: 'web-${baseName}'
    location: location
    tags: tags
  }
}

output functionAppName string = coreFunctions.outputs.appName
output functionAppFqdn string = coreFunctions.outputs.defaultHostname
output bffFunctionAppName string = bffFunction.outputs.appName
output bffFunctionAppFqdn string = bffFunction.outputs.defaultHostname
output webAppUrl string = swa.outputs.appUrl
