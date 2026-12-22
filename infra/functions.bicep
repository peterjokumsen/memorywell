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
param identityPrincipalId string
param appInsightsConnectionString string
param corsAllowedOrigins string = ''
param keyVaultUri string
param postgresConnKey string
param eventGridDomainEndpoint string = ''
param privateEndpointsSubnetId string = ''
param coreFunctionsSubnetId string = ''
param bffFunctionsSubnetId string = ''
param serviceBusPrivateDnsZoneId string = ''
param enableServiceBusPrivateEndpoint bool = false

var globalInputs GlobalInputs = {
  acrName: ''
  cosmosAccountName: ''
  cosmosDatabase: ''
  keyVaultName: ''
  mode: 'all'
  location: location
  baseName: baseName
  environment: environment
  containerImage: ''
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

module serviceBus './modules/servicebus.bicep' = {
  name: '${deployment().name}-sb'
  scope: rg
  params: {
    inputs: inputs
    identityPrincipalIds: [identityPrincipalId]
    privateEndpointsSubnetId: privateEndpointsSubnetId
    serviceBusPrivateDnsZoneId: serviceBusPrivateDnsZoneId
    enablePrivateEndpoint: enableServiceBusPrivateEndpoint
  }
}

module coreFunctions './modules/functions.bicep' = {
  name: '${deployment().name}-core'
  scope: rg
  params: {
    inputs: inputs
    storageAccountName: storageAccountName
    deploymentContainerName: deploymentContainerName
    serviceBusNamespace: serviceBus.outputs.namespaceName
    cosmosAccountEndpoint: cosmosAccountEndpoint
    cosmosDatabase: cosmosDatabase
    identityClientId: identityClientId
    identityId: identityId
    appInsightsConnectionString: appInsightsConnectionString
    corsAllowedOrigins: corsAllowedOrigins
    keyVaultUri: keyVaultUri
    postgresConnKey: postgresConnKey
    eventGridDomainEndpoint: eventGridDomainEndpoint
    functionsSubnetId: coreFunctionsSubnetId
  }
}

module dlqAlert './modules/dlqalert.bicep' = {
  name: '${deployment().name}-dlqalert'
  scope: rg
  params: {
    inputs: inputs
    serviceBusNamespace: serviceBus.outputs.namespaceName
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
    eventGridDomainEndpoint: eventGridDomainEndpoint
    functionsSubnetId: bffFunctionsSubnetId
  }
}

output serviceBusNamespaceName string = serviceBus.outputs.namespaceName
output functionAppName string = coreFunctions.outputs.appName
output functionAppFqdn string = coreFunctions.outputs.defaultHostname
output eventHandlerBaseUrl string = coreFunctions.outputs.eventHandlerBaseUrl
output bffFunctionAppName string = bffFunction.outputs.appName
output bffFunctionAppFqdn string = bffFunction.outputs.defaultHostname
output dlqAlertId string = dlqAlert.outputs.id
