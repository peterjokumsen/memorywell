import { GlobalInputs } from '../_types.bicep'

@export()
type ResourceGroupInputs = {
  global: GlobalInputs
  @description('Resource group name.')
  resourceGroupName: string
  @description('Tags to include for resources.')
  tags: object
}

@export()
type EventGridFunctions = {
  timerCadence: string? // HTTP trigger for checkin.due
  voiceReceived: string? // HTTP trigger for voice.received
  memoryRecordedBridge: string? // Bridge to SB topic 'memory.recorded'
  memoryFlaggedReview: string? // Owner review queue Function
  aliasRequestedBridge: string? // Bridge to SB topic 'alias.requested'
  aliasUpdatedBridge: string? // Bridge to SB topic 'alias.updated'
}

@export()
type ServiceBusTopics = {
  memoryRecorded: string
  memoryFlagged: string
  aliasRequested: string
  aliasUpdated: string
}
