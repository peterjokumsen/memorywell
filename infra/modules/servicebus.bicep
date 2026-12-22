import { ResourceGroupInputs, ServiceBusTopics } from './_types.bicep'

param inputs ResourceGroupInputs
param identityPrincipalIds string[]
param privateEndpointsSubnetId string = ''
param serviceBusPrivateDnsZoneId string = ''
param enablePrivateEndpoint bool = false

var usePrivateEndpoint = enablePrivateEndpoint && !empty(privateEndpointsSubnetId) && !empty(serviceBusPrivateDnsZoneId)

resource ns 'Microsoft.ServiceBus/namespaces@2024-01-01' = {
  name: 'sb-${inputs.global.baseName}-${inputs.global.environment}'
  location: inputs.global.location
  tags: inputs.tags
  sku: {
    name: 'Standard'
    tier: 'Standard'
  }
  identity: {
    type: 'SystemAssigned'
  }
  properties: {
    publicNetworkAccess: usePrivateEndpoint ? 'Disabled' : 'Enabled'
  }
}

resource queue 'Microsoft.ServiceBus/namespaces/queues@2024-01-01' = {
  parent: ns
  name: 'transcription'
  properties: {
    deadLetteringOnMessageExpiration: true
    maxDeliveryCount: 10
    lockDuration: 'PT30S'
    requiresDuplicateDetection: true
    duplicateDetectionHistoryTimeWindow: 'PT10M'
  }
}

var recordedTopic = 'memory.recorded'
var flaggedTopic = 'memory.flagged'
var aliasRequestedTopic = 'alias.requested'
var aliasUpdatedTopic = 'alias.updated'
var embeddingSub = 'memory-writer'
var digestSub = 'memory-digest'
var guardianSub = 'guardian-review'
var ownerReviewSub = 'owner-review'
var topicConfigs array = [
  { name: recordedTopic, subs: [embeddingSub, digestSub, guardianSub] }
  { name: flaggedTopic, subs: [ownerReviewSub] }
  { name: aliasRequestedTopic, subs: [guardianSub] }
  { name: aliasUpdatedTopic, subs: [guardianSub] }
]

resource topics 'Microsoft.ServiceBus/namespaces/topics@2024-01-01' = [
  for topic in topicConfigs: {
    parent: ns
    name: topic.name
    properties: {
      requiresDuplicateDetection: true
      duplicateDetectionHistoryTimeWindow: 'PT10M'
    }
  }
]

module subs 'servicebus-subs.bicep' = [
  for topic in topicConfigs: {
    name: '${deployment().name}-${topic.name}-subs'
    params: {
      namespaceName: ns.name
      topicName: topic.name
      subNames: topic.subs
    }
    dependsOn: topics
  }
]

module receiverRoles 'servicebus-roles.bicep' = {
  name: '${deployment().name}-roles'
  params: {
    identityPrincipalIds: identityPrincipalIds
    namespaceName: ns.name
    queueName: queue.name
    topicSubscriptions: [
      { topic: recordedTopic, sub: embeddingSub }
      { topic: recordedTopic, sub: digestSub }
      { topic: recordedTopic, sub: guardianSub }
      { topic: flaggedTopic, sub: ownerReviewSub }
      { topic: aliasRequestedTopic, sub: guardianSub }
      { topic: aliasUpdatedTopic, sub: guardianSub }
    ]
  }
  dependsOn: subs
}

module privateEndpoint './private-endpoint.bicep' = if (usePrivateEndpoint) {
  name: '${deployment().name}-servicebus-pe'
  params: {
    name: 'pe-${ns.name}'
    location: inputs.global.location
    tags: inputs.tags
    subnetId: privateEndpointsSubnetId
    privateDnsZoneId: serviceBusPrivateDnsZoneId
    serviceId: ns.id
    groupId: 'namespace'
  }
}

output namespaceName string = ns.name
output queueName string = queue.name
output topicNames array = [for t in topicConfigs: t.name]
output topics ServiceBusTopics = {
  memoryRecorded: recordedTopic
  memoryFlagged: flaggedTopic
  aliasRequested: aliasRequestedTopic
  aliasUpdated: aliasUpdatedTopic
}
