import { GlobalInputs, EnvironmentType } from './_types.bicep'
import { ResourceGroupInputs } from './modules/_types.bicep'

targetScope = 'subscription'

param location string
param baseName string
param environment EnvironmentType
param resourceGroupName string
param storageAccountId string
param dlqContainerName string
param identityPrincipalId string
param functionHandlerBaseUrl string
@secure()
param functionKey string
param deployEventSubscriptions bool = true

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

module eventGrid './modules/eventgrid.bicep' = {
  name: '${deployment().name}-eventgrid'
  scope: rg
  params: {
    inputs: inputs
    functionHandlerBaseUrl: deployEventSubscriptions ? functionHandlerBaseUrl : ''
    functionKey: functionKey
    publisherPrincipalIds: [identityPrincipalId]
    deadLetterStorage: { storageAccountId: storageAccountId, containerName: dlqContainerName }
  }
}

output eventGridDomainName string = eventGrid.outputs.domainName
output eventGridDomainEndpoint string = eventGrid.outputs.domainEndpoint
