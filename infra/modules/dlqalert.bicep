import { ResourceGroupInputs } from './_types.bicep'

param inputs ResourceGroupInputs
param storageAccountId string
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
    description: 'Storage queue message depth alert (includes poison queues)'
    severity: 2
    enabled: true
    scopes: [
      '${storageAccountId}/queueServices/default'
    ]
    evaluationFrequency: 'PT5M'
    windowSize: 'PT1H'
    criteria: {
      'odata.type': 'Microsoft.Azure.Monitor.SingleResourceMultipleMetricCriteria'
      allOf: [
        {
          name: 'QueueMessageDepth'
          metricNamespace: 'Microsoft.Storage/storageAccounts/queueServices'
          metricName: 'QueueMessageCount'
          operator: 'GreaterThan'
          threshold: 0
          timeAggregation: 'Average'
          criterionType: 'StaticThresholdCriterion'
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
          metricNamespace: 'Microsoft.EventGrid/domains'
          metricName: 'DeadLetteredCount'
          operator: 'GreaterThan'
          threshold: 0
          timeAggregation: 'Total'
          criterionType: 'StaticThresholdCriterion'
        }
        {
          name: 'FailedDeliveries'
          metricNamespace: 'Microsoft.EventGrid/domains'
          metricName: 'DeliveryAttemptFailCount'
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
