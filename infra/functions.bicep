import { GlobalInputs, EnvironmentType, classificationTags, resolveProfile } from './_types.bicep'
import { ResourceGroupInputs } from './modules/_types.bicep'

targetScope = 'subscription'

param location string
param baseName string
param environment EnvironmentType
param resourceGroupName string
param storageAccountName string
param bffDeploymentContainerName string = 'bff-deployment'
param cosmosAccountEndpoint string
param cosmosDatabase string
param identityId string
param identityClientId string
param appInsightsConnectionString string
@description('Static Web App SKU; Free is the default target and Standard requires an owner-approved blocker.')
@allowed(['Free', 'Standard'])
param swaSku string = 'Free'
param corsAllowedOrigins string = ''
param entraIssuer string = ''
param entraApiClientId string = ''
param entraTenantId string = ''
param entraJwksUri string = ''
param entraDiscoveryUrl string = ''
param mcpResourceUrl string = ''
param mcpAuthorizationServers string = ''
param integrationAllowedScopes string = ''
param integrationAllowedClientIds string = ''
param bffFunctionsSubnetId string = ''
param enableDevSyntheticUsers bool = false

var profile = resolveProfile(environment)
var privateProfile = profile.privateNetworkingRequired
var devProfile = environment == 'dev'
var devNetworkOverride = devProfile && !empty(bffFunctionsSubnetId)
var missingNetworkIntegration = privateProfile && empty(bffFunctionsSubnetId)
var networkGuard = devNetworkOverride
  ? fail('Dev profile must not integrate Function Apps with a VNet subnet.')
  : missingNetworkIntegration ? fail('Private profiles require the BFF Function subnet ID for VNet integration.') : ''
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
  developerPrincipalObjectId: ''
}
var tags = classificationTags(baseName, environment)
var inputs ResourceGroupInputs = { global: globalInputs, resourceGroupName: resourceGroupName, tags: tags }

resource rg 'Microsoft.Resources/resourceGroups@2025-04-01' existing = { name: resourceGroupName }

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
    entraIssuer: entraIssuer
    entraApiClientId: entraApiClientId
    entraTenantId: entraTenantId
    entraJwksUri: entraJwksUri
    entraDiscoveryUrl: entraDiscoveryUrl
    mcpResourceUrl: mcpResourceUrl
    mcpAuthorizationServers: mcpAuthorizationServers
    integrationAllowedScopes: integrationAllowedScopes
    integrationAllowedClientIds: integrationAllowedClientIds
    functionsSubnetId: privateProfile ? bffFunctionsSubnetId : ''
    enableDevSyntheticUsers: enableDevSyntheticUsers
  }
}

module swa './modules/swa.bicep' = {
  name: '${deployment().name}-swa'
  scope: rg
  params: {
    sku: swaSku
    name: 'web-${baseName}-${environment}'
    location: location
    tags: tags
  }
}

output bffFunctionAppName string = bffFunction.outputs.appName
output bffFunctionAppFqdn string = bffFunction.outputs.defaultHostname
output webAppUrl string = swa.outputs.appUrl
output webAppSku string = swa.outputs.sku
