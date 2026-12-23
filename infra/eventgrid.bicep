import { GlobalInputs, EnvironmentType } from './_types.bicep'
import { ResourceGroupInputs } from './modules/_types.bicep'

targetScope = 'subscription'

param location string
param baseName string
param environment EnvironmentType
param resourceGroupName string
param storageAccountId string
param storageAccountName string
param dlqContainerName string
param identityPrincipalId string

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

// Keep aligned with infra/modules/eventgrid.bicep, storage.bicep and Functions
// queue triggers. Poison queues are <queue>-poison in the same storage account.
var eventGridQueueNames = [
  'cadence'
  'transcription'
  'memory-writer'
  'memory-digest'
  'guardian-review'
  'owner-review'
  'alias-requested'
  'alias-updated'
]

module eventGrid './modules/eventgrid.bicep' = {
  name: '${deployment().name}-eventgrid'
  scope: rg
  params: {
    inputs: inputs
    storageAccountId: storageAccountId
    storageAccountName: storageAccountName
    deadLetterStorage: { storageAccountId: storageAccountId, containerName: dlqContainerName }
    publisherPrincipalIds: [identityPrincipalId]
  }
}

module dlqAlert './modules/dlqalert.bicep' = {
  name: '${deployment().name}-dlqalert'
  scope: rg
  params: {
    inputs: inputs
    storageAccountId: storageAccountId
    eventGridDomainId: eventGrid.outputs.domainId
    poisonQueueNames: [for queueName in eventGridQueueNames: '${queueName}-poison']
  }
}

output eventGridDomainName string = eventGrid.outputs.domainName
output eventGridDomainEndpoint string = eventGrid.outputs.domainEndpoint
output messagingQueueNames array = eventGrid.outputs.queueNames
output eventSubscriptionNames array = eventGrid.outputs.eventSubscriptionNames
output dlqAlertId string = dlqAlert.outputs.id
