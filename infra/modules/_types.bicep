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
type ServiceBusTopics = {
  memoryRecorded: string
  memoryFlagged: string
  aliasRequested: string
  aliasUpdated: string
}
