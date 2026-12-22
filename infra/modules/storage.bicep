import { ResourceGroupInputs } from './_types.bicep'

targetScope = 'resourceGroup'

param inputs ResourceGroupInputs
@minValue(1)
param softDeleteRetentionDays int = 30
@minValue(1)
param derivedCoolAfterDays int = 30
@minValue(1)
param derivedColdAfterDays int = 180
@minValue(1)
param tempUploadsRetentionDays int = 7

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

output storageAccountId string = sa.id
output storageAccountName string = sa.name
output dlqContainerName string = dlqContainer.name
output deploymentContainerName string = deploymentContainer.name
output bffDeploymentContainerName string = bffDeploymentContainer.name
output mediaDerivedContainerName string = mediaDerivedContainer.name
output temporaryUploadsContainerName string = temporaryUploadsContainer.name
output staticWebsiteEndpoint string = sa.properties.primaryEndpoints.web
