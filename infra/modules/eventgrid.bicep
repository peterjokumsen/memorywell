import { ResourceGroupInputs } from './_types.bicep'

param inputs ResourceGroupInputs
param functionHandlerBaseUrl string
@secure()
param functionKey string
// Dead-letter storage (expect platform.bicep to output these)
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

// Least-privilege publishing permission for each identity that emits domain events.
var eventGridDataSenderRoleId = 'd5a91429-5739-47e2-a06b-3470a27159e7'

// =====================================================================
// Handler endpoints (Function-key authenticated)
// =====================================================================
var functionKeyQuery = empty(functionKey) ? '' : '?code=${uriComponentToString(functionKey)}'
var functionEndpoints = {
  timerCadence: '${functionHandlerBaseUrl}/checkin-due${functionKeyQuery}'
  voiceReceived: '${functionHandlerBaseUrl}/voice-received${functionKeyQuery}'
  memoryRecordedBridge: '${functionHandlerBaseUrl}/memory-recorded${functionKeyQuery}'
  memoryFlaggedReview: '${functionHandlerBaseUrl}/memory-flagged${functionKeyQuery}'
  aliasRequestedBridge: '${functionHandlerBaseUrl}/alias-requested${functionKeyQuery}'
  aliasUpdatedBridge: '${functionHandlerBaseUrl}/alias-updated${functionKeyQuery}'
}

var defaultRetryPolicy resourceInput<'Microsoft.EventGrid/domains/eventSubscriptions@2025-02-15'>.properties.retryPolicy = {
  maxDeliveryAttempts: 30
  eventTimeToLiveInMinutes: 1440 // 24h
  //  retryPolicyType: 'ExponentialBackoff'
  //  minRetryIntervalInMinutes: 5
  //  maxRetryIntervalInMinutes: 60
}

// =====================================================================
// Event subscriptions (one per event type, with filters + DLQ)
// =====================================================================

type subDetails = {
  name: string
  isEnabled: bool
  destination: resourceInput<'Microsoft.EventGrid/domains/eventSubscriptions@2025-02-15'>.properties.destination
  filter: resourceInput<'Microsoft.EventGrid/domains/eventSubscriptions@2025-02-15'>.properties.filter
  retryPolicy: resourceInput<'Microsoft.EventGrid/domains/eventSubscriptions@2025-02-15'>.properties.retryPolicy?
}

var subs subDetails[] = [
  // checkin.due -> Prompter (direct)
  {
    name: 'checkin-due-prompter'
    isEnabled: !empty(functionHandlerBaseUrl) && !empty(functionEndpoints.timerCadence)
    destination: {
      endpointType: 'WebHook'
      properties: { endpointUrl: functionEndpoints.timerCadence }
    }
    filter: { includedEventTypes: ['checkin.due'] }
  }
  // voice.received -> transcription queue (direct)
  {
    name: 'voice-received-transcription'
    isEnabled: !empty(functionHandlerBaseUrl) && !empty(functionEndpoints.voiceReceived)
    destination: {
      endpointType: 'WebHook'
      properties: { endpointUrl: functionEndpoints.voiceReceived }
    }
    filter: { includedEventTypes: ['voice.received'] }
  }
  // memory.recorded -> Service Bus bridge (fan-out via SB)
  {
    name: 'memory-recorded-to-sb'
    isEnabled: !empty(functionHandlerBaseUrl) && !empty(functionEndpoints.memoryRecordedBridge)
    destination: {
      endpointType: 'WebHook'
      properties: { endpointUrl: functionEndpoints.memoryRecordedBridge }
    }
    filter: { includedEventTypes: ['memory.recorded'] }
  }
  // memory.flagged -> Owner review queue (direct)
  {
    name: 'memory-flagged-to-review'
    isEnabled: !empty(functionHandlerBaseUrl) && !empty(functionEndpoints.memoryFlaggedReview)
    destination: {
      endpointType: 'WebHook'
      properties: { endpointUrl: functionEndpoints.memoryFlaggedReview }
    }
    filter: { includedEventTypes: ['memory.flagged'] }
  }
  // alias.requested -> Service Bus bridge (Guardian validation)
  {
    name: 'alias-requested-to-sb'
    isEnabled: !empty(functionHandlerBaseUrl) && !empty(functionEndpoints.aliasRequestedBridge)
    destination: {
      endpointType: 'WebHook'
      properties: { endpointUrl: functionEndpoints.aliasRequestedBridge }
    }
    filter: { includedEventTypes: ['alias.requested'] }
  }
  // alias.updated -> Service Bus bridge (cache invalidation + Prompter confirm)
  {
    name: 'alias-updated-to-sb'
    isEnabled: !empty(functionHandlerBaseUrl) && !empty(functionEndpoints.aliasUpdatedBridge)
    destination: {
      endpointType: 'WebHook'
      properties: { endpointUrl: functionEndpoints.aliasUpdatedBridge }
    }
    filter: { includedEventTypes: ['alias.updated'] }
  }
]

var enabledSubs = filter(subs, s => s.isEnabled)

// =====================================================================
// Event Grid custom domain for app-level events
// =====================================================================
resource domain 'Microsoft.EventGrid/domains@2025-02-15' = {
  name: 'evg-${inputs.global.baseName}-${inputs.global.environment}'
  location: inputs.global.location
  tags: inputs.tags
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

resource eventSubs 'Microsoft.EventGrid/domains/eventSubscriptions@2025-02-15' = [
  for sub in enabledSubs: {
    parent: domain
    name: sub.name
    dependsOn: [domainTopics]
    properties: {
      destination: sub.destination
      filter: sub.filter
      retryPolicy: sub.?retryPolicy ?? defaultRetryPolicy
      deadLetterDestination: !empty(deadLetterStorage.storageAccountId)
        ? {
            endpointType: 'StorageBlob'
            properties: {
              resourceId: deadLetterStorage.storageAccountId
              blobContainerName: deadLetterStorage.containerName
            }
          }
        : {}
    }
  }
]

output domainName string = domain.name
output domainEndpoint string = domain.properties.endpoint
output topicNames array = activeTopics
output publisherRoleAssignments array = [for i in range(0, length(publisherPrincipalIds)): publisherRoles[i].id]
