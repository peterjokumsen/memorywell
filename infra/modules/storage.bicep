import { ResourceGroupInputs } from './_types.bicep'

targetScope = 'resourceGroup'

param inputs ResourceGroupInputs
param deploymentPrincipalObjectId string = ''
@minValue(1)
param softDeleteRetentionDays int = 30
@minValue(1)
param derivedCoolAfterDays int = 30
@minValue(1)
param derivedColdAfterDays int = 180
@minValue(1)
param tempUploadsRetentionDays int = 7

// Direct Event Grid -> Storage Queue delivery queues. Keep names identical to
// infra/modules/eventgrid.bicep and backends/workers queue triggers.
var messagingQueues = [
  'cadence'
  'transcription'
  'memory-writer'
  'memory-digest'
  'guardian-review'
  'owner-review'
  'alias-requested'
  'alias-updated'
]
var poisonQueues = [for queueName in messagingQueues: '${queueName}-poison']

resource sa 'Microsoft.Storage/storageAccounts@2023-01-01' = {
  name: 'st${uniqueString(inputs.global.baseName, inputs.global.environment, resourceGroup().id)}'
  location: inputs.global.location
  tags: inputs.tags
  sku: {
    name: 'Standard_LRS'
  }
  kind: 'StorageV2'
  identity: {
    type: 'SystemAssigned'
  }
  properties: {
    allowBlobPublicAccess: false
    minimumTlsVersion: 'TLS1_2'
    publicNetworkAccess: 'Enabled'
    encryption: {
      services: {
        blob: {
          enabled: true
        }
        file: {
          enabled: true
        }
      }
      keySource: 'Microsoft.Storage'
      requireInfrastructureEncryption: true
    }
  }
}

resource blobService 'Microsoft.Storage/storageAccounts/blobServices@2023-01-01' = {
  parent: sa
  name: 'default'
  properties: {
    isVersioningEnabled: true
    deleteRetentionPolicy: {
      enabled: true
      days: softDeleteRetentionDays
    }
    containerDeleteRetentionPolicy: {
      enabled: true
      days: softDeleteRetentionDays
    }
    cors: {
      corsRules: [
        {
          allowedOrigins: ['*']
          allowedMethods: ['GET', 'HEAD', 'OPTIONS']
          allowedHeaders: ['*']
          exposedHeaders: ['*']
          maxAgeInSeconds: 3600
        }
      ]
    }
  }
}

resource queueService 'Microsoft.Storage/storageAccounts/queueServices@2023-01-01' = {
  parent: sa
  name: 'default'
}

resource messagingQueueResources 'Microsoft.Storage/storageAccounts/queueServices/queues@2023-01-01' = [
  for queueName in messagingQueues: {
    parent: queueService
    name: queueName
  }
]

resource poisonQueueResources 'Microsoft.Storage/storageAccounts/queueServices/queues@2023-01-01' = [
  for queueName in poisonQueues: {
    parent: queueService
    name: queueName
  }
]

resource dlqContainer 'Microsoft.Storage/storageAccounts/blobServices/containers@2023-01-01' = {
  parent: blobService
  name: 'eventgrid-dlq'
}

resource deploymentContainer 'Microsoft.Storage/storageAccounts/blobServices/containers@2023-01-01' = {
  parent: blobService
  name: toLower('app-package-func-${inputs.global.baseName}-${inputs.global.environment}')
}

resource bffDeploymentContainer 'Microsoft.Storage/storageAccounts/blobServices/containers@2023-01-01' = {
  parent: blobService
  name: 'bff-deployment'
}

resource voiceContainer 'Microsoft.Storage/storageAccounts/blobServices/containers@2023-01-01' = {
  parent: blobService
  name: 'voice-notes'
}

resource photoContainer 'Microsoft.Storage/storageAccounts/blobServices/containers@2023-01-01' = {
  parent: blobService
  name: 'photos'
}

resource mediaDerivedContainer 'Microsoft.Storage/storageAccounts/blobServices/containers@2023-01-01' = {
  parent: blobService
  name: 'media-derived'
}

resource temporaryUploadsContainer 'Microsoft.Storage/storageAccounts/blobServices/containers@2023-01-01' = {
  parent: blobService
  name: 'temporary-uploads'
}

// Tier regenerable derivatives to lower-cost tiers; expire only temporary
// uploads. Canonical originals (photos/voice-notes) and backups are never
// expired by lifecycle policy.
resource lifecyclePolicy 'Microsoft.Storage/storageAccounts/managementPolicies@2023-01-01' = {
  parent: sa
  name: 'default'
  dependsOn: [blobService]
  properties: {
    policy: {
      rules: [
        {
          enabled: true
          name: 'derived-media-tiering'
          type: 'Lifecycle'
          definition: {
            filters: {
              blobTypes: ['blockBlob']
              prefixMatch: ['media-derived/']
            }
            actions: {
              baseBlob: {
                tierToCool: {
                  daysAfterModificationGreaterThan: derivedCoolAfterDays
                }
                tierToCold: {
                  daysAfterModificationGreaterThan: derivedColdAfterDays
                }
              }
            }
          }
        }
        {
          enabled: true
          name: 'temporary-uploads-expiry'
          type: 'Lifecycle'
          definition: {
            filters: {
              blobTypes: ['blockBlob']
              prefixMatch: ['temporary-uploads/']
            }
            actions: {
              baseBlob: {
                delete: {
                  daysAfterModificationGreaterThan: tempUploadsRetentionDays
                }
              }
            }
          }
        }
      ]
    }
  }
}

var storageBlobDataContributorRoleId = 'ba92f5b4-2d11-453d-a403-e96b0029c9fe'

// Scoped deployment identity for staging/prod MFE publication; dev uses the
// explicit interactive/CI grants in the CLI instead.
resource deploymentBlobDataContributor 'Microsoft.Authorization/roleAssignments@2022-04-01' = if (!empty(deploymentPrincipalObjectId)) {
  name: guid(sa.id, deploymentPrincipalObjectId, storageBlobDataContributorRoleId)
  scope: sa
  properties: {
    roleDefinitionId: subscriptionResourceId(
      'Microsoft.Authorization/roleDefinitions',
      storageBlobDataContributorRoleId
    )
    principalId: deploymentPrincipalObjectId
    principalType: 'ServicePrincipal'
  }
}

output storageAccountId string = sa.id
output storageAccountName string = sa.name
output dlqContainerName string = dlqContainer.name
output deploymentContainerName string = deploymentContainer.name
output bffDeploymentContainerName string = bffDeploymentContainer.name
output mediaDerivedContainerName string = mediaDerivedContainer.name
output temporaryUploadsContainerName string = temporaryUploadsContainer.name
output messagingQueueNames array = messagingQueues
output poisonQueueNames array = poisonQueues
output messagingQueueNamesCsv string = join(messagingQueues, ',')
output staticWebsiteEndpoint string = sa.properties.primaryEndpoints.web
