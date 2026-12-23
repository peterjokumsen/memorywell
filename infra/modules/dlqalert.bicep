import { ResourceGroupInputs } from './_types.bicep'

param inputs ResourceGroupInputs
param storageAccountId string
param poisonQueueNames string[] = []
param eventGridDomainId string = ''
param actionGroupId string = ''

var alertActions = empty(actionGroupId)
  ? []
  : [
      { actionGroupId: actionGroupId }
    ]

// Poison-queue depth signal for the direct Storage Queue consumers.
resource poisonQueueAlert 'Microsoft.Insights/metricAlerts@2018-03-01' = {
  name: 'dlq-${inputs.global.baseName}-${inputs.global.environment}'
  location: 'global'
  tags: inputs.tags
  properties: {
    description: 'Poison queue message depth alert (Storage Queue consumers)'
    severity: 2
    enabled: true
    scopes: [
      storageAccountId
    ]
    evaluationFrequency: 'PT5M'
    windowSize: 'PT5M'
    criteria: {
      'odata.type': 'Microsoft.Azure.Monitor.SingleResourceMultipleMetricCriteria'
      allOf: [
        {
          name: 'PoisonQueueDepth'
          metricName: 'QueueMessageCount'
          operator: 'GreaterThan'
          threshold: 0
          timeAggregation: 'Maximum'
          criterionType: 'StaticThresholdCriterion'
          dimensions: !empty(poisonQueueNames)
            ? [
                {
                  name: 'QueueName'
                  operator: 'Include'
                  values: poisonQueueNames
                }
              ]
            : []
        }
      ]
    }
    actions: alertActions
  }
}

// Event Grid delivery failures/dead letters are distinct from poison queues.
resource deadLetterAlert 'Microsoft.Insights/metricAlerts@2018-03-01' = if (!empty(eventGridDomainId)) {
  name: 'eventgrid-dlq-${inputs.global.baseName}-${inputs.global.environment}'
  location: 'global'
  tags: inputs.tags
  properties: {
    description: 'Event Grid delivery failure/dead-letter alert'
    severity: 2
    enabled: true
    scopes: [
      eventGridDomainId
    ]
    evaluationFrequency: 'PT5M'
    windowSize: 'PT5M'
    criteria: {
      'odata.type': 'Microsoft.Azure.Monitor.SingleResourceMultipleMetricCriteria'
      allOf: [
        {
          name: 'DeadLetteredEvents'
          metricName: 'DeadLetteredEventCount'
          operator: 'GreaterThan'
          threshold: 0
          timeAggregation: 'Total'
          criterionType: 'StaticThresholdCriterion'
        }
        {
          name: 'FailedDeliveries'
          metricName: 'DeliveryFailureCount'
          operator: 'GreaterThan'
          threshold: 0
          timeAggregation: 'Total'
          criterionType: 'StaticThresholdCriterion'
        }
      ]
    }
    actions: alertActions
  }
}

output id string = poisonQueueAlert.id
output deadLetterAlertId string = !empty(eventGridDomainId) ? deadLetterAlert.id : ''
