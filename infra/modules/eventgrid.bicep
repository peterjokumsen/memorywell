import { ResourceGroupInputs } from './_types.bicep'

param inputs ResourceGroupInputs
param storageAccountId string
param storageAccountName string = ''
param deadLetterStorage object = {
  storageAccountId: ''
  containerName: 'eventgrid-dlq'
}
param publisherPrincipalIds string[] = []

var activeTopics = [
  'checkin-due'
  'voice-received'
  'memory-recorded'
  'memory-flagged'
  'alias-requested'
  'alias-updated'
  'invite-claimed'
]

// Logical queues must match infra/modules/storage.bicep and the Functions queue
// triggers. memory.recorded has three independent queues/subscriptions (no
// competing consumers); invite.claimed intentionally has no consumer yet.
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

type routeDetails = {
  name: string
  eventType: string
  topic: string
  queue: string
}

var routes routeDetails[] = [
  {
    name: 'checkin-due-cadence'
    eventType: 'checkin.due'
    topic: 'checkin-due'
    queue: 'cadence'
  }
  {
    name: 'voice-received-transcription'
    eventType: 'voice.received'
    topic: 'voice-received'
    queue: 'transcription'
  }
  {
    name: 'memory-recorded-memory-writer'
    eventType: 'memory.recorded'
    topic: 'memory-recorded'
    queue: 'memory-writer'
  }
  {
    name: 'memory-recorded-memory-digest'
    eventType: 'memory.recorded'
    topic: 'memory-recorded'
    queue: 'memory-digest'
  }
  {
    name: 'memory-recorded-guardian-review'
    eventType: 'memory.recorded'
    topic: 'memory-recorded'
    queue: 'guardian-review'
  }
  {
    name: 'memory-flagged-owner-review'
    eventType: 'memory.flagged'
    topic: 'memory-flagged'
    queue: 'owner-review'
  }
  {
    name: 'alias-requested-guardian-review'
    eventType: 'alias.requested'
    topic: 'alias-requested'
    queue: 'alias-requested'
  }
  {
    name: 'alias-updated-guardian-review'
    eventType: 'alias.updated'
    topic: 'alias-updated'
    queue: 'alias-updated'
  }
]

// Least-privilege roles: Event Grid publisher, queue delivery sender and blob
// dead-letter writer. The Event Grid domain system-assigned identity delivers
// directly to Storage Queues without webhook endpoints or Function keys.
var eventGridDataSenderRoleId = 'd5a91429-5739-47e2-a06b-3470a27159e7'
var storageQueueDataMessageSenderRoleId = 'c6a89b2d-59bc-44d0-9896-0f6e12d7b80d'
var storageBlobDataContributorRoleId = 'ba92f5b4-2d11-453d-a403-e96b0029c9fe'

var resolvedStorageAccountName = empty(storageAccountName) ? last(split(storageAccountId, '/')) : storageAccountName

var defaultRetryPolicy resourceInput<'Microsoft.EventGrid/domains/eventSubscriptions@2025-02-15'>.properties.retryPolicy = {
  maxDeliveryAttempts: 30
  eventTimeToLiveInMinutes: 1440 // 24h
}

// =====================================================================
// Event Grid custom domain for app-level events
// =====================================================================
resource domain 'Microsoft.EventGrid/domains@2025-02-15' = {
  name: 'evg-${inputs.global.baseName}-${inputs.global.environment}'
  location: inputs.global.location
  tags: inputs.tags
  identity: {
    type: 'SystemAssigned'
  }
  properties: {
    autoCreateTopicWithFirstSubscription: false
    autoDeleteTopicWithLastSubscription: false
    inboundIpRules: [
      {
        ipMask: '0.0.0.0/0'
        action: 'Allow'
      }
    ]
    publicNetworkAccess: 'Enabled'
    inputSchema: 'EventGridSchema'
  }
}

// Event Grid domain topics are explicit because autoCreateTopicWithFirstSubscription is off.
resource domainTopics 'Microsoft.EventGrid/domains/topics@2025-02-15' = [
  for topicName in activeTopics: {
    parent: domain
    name: topicName
  }
]

resource publisherRoles 'Microsoft.Authorization/roleAssignments@2022-04-01' = [
  for principalId in publisherPrincipalIds: {
    scope: domain
    name: guid(domain.id, principalId, eventGridDataSenderRoleId)
    properties: {
      roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', eventGridDataSenderRoleId)
      principalId: principalId
      principalType: 'ServicePrincipal'
    }
  }
]

resource storage 'Microsoft.Storage/storageAccounts@2023-01-01' existing = {
  name: resolvedStorageAccountName
}

resource queueService 'Microsoft.Storage/storageAccounts/queueServices@2023-01-01' existing = {
  parent: storage
  name: 'default'
}

resource queues 'Microsoft.Storage/storageAccounts/queueServices/queues@2023-01-01' existing = [
  for queueName in eventGridQueueNames: {
    parent: queueService
    name: queueName
  }
]

resource queueSenderRoles 'Microsoft.Authorization/roleAssignments@2022-04-01' = [
  for i in range(0, length(eventGridQueueNames)): {
    scope: queues[i]
    name: guid(queues[i].id, domain.id, storageQueueDataMessageSenderRoleId)
    properties: {
      roleDefinitionId: subscriptionResourceId(
        'Microsoft.Authorization/roleDefinitions',
        storageQueueDataMessageSenderRoleId
      )
      principalId: domain.identity.principalId
      principalType: 'ServicePrincipal'
    }
  }
]

resource dlqContainer 'Microsoft.Storage/storageAccounts/blobServices/containers@2023-01-01' existing = if (!empty(deadLetterStorage.storageAccountId)) {
  name: '${resolvedStorageAccountName}/default/${deadLetterStorage.containerName}'
}

resource deadLetterRole 'Microsoft.Authorization/roleAssignments@2022-04-01' = if (!empty(deadLetterStorage.storageAccountId)) {
  scope: dlqContainer
  name: guid(dlqContainer.id, domain.id, storageBlobDataContributorRoleId)
  properties: {
    roleDefinitionId: subscriptionResourceId(
      'Microsoft.Authorization/roleDefinitions',
      storageBlobDataContributorRoleId
    )
    principalId: domain.identity.principalId
    principalType: 'ServicePrincipal'
  }
}

// One independent Storage Queue subscription per consumed route. Group-level
// retry/TTL is preserved; Event Grid roles are created before subscriptions.
resource eventSubs 'Microsoft.EventGrid/domains/eventSubscriptions@2025-02-15' = [
  for route in routes: {
    parent: domain
    name: route.name
    dependsOn: [
      domainTopics
      queueSenderRoles
      deadLetterRole
    ]
    properties: {
      deliveryWithResourceIdentity: {
        identity: {
          type: 'SystemAssigned'
        }
        destination: {
          endpointType: 'StorageQueue'
          properties: {
            resourceId: storageAccountId
            queueName: route.queue
          }
        }
      }
      filter: {
        includedEventTypes: [
          route.eventType
        ]
      }
      retryPolicy: defaultRetryPolicy
      deadLetterWithResourceIdentity: !empty(deadLetterStorage.storageAccountId)
        ? {
            identity: {
              type: 'SystemAssigned'
            }
            deadLetterDestination: {
              endpointType: 'StorageBlob'
              properties: {
                resourceId: deadLetterStorage.storageAccountId
                blobContainerName: deadLetterStorage.containerName
              }
            }
          }
        : null
    }
  }
]

output domainId string = domain.id
output domainName string = domain.name
output domainEndpoint string = domain.properties.endpoint
output identityPrincipalId string = domain.identity.principalId
output topicNames array = activeTopics
output queueNames array = eventGridQueueNames
output eventSubscriptionNames array = [for route in routes: route.name]
output publisherRoleAssignments array = [for i in range(0, length(publisherPrincipalIds)): publisherRoles[i].id]
