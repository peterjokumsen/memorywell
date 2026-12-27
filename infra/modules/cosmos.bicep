import { ResourceGroupInputs } from './_types.bicep'
import { resolveProfile } from '../_types.bicep'

param inputs ResourceGroupInputs
param identityPrincipalIds string[]
param deploymentPrincipalObjectId string = ''
param signedInPrincipalObjectId string = ''
@allowed(['serverless', 'provisioned'])
param cosmosMode string = 'serverless'
// Free tier is provisioned-only and requires subscription/region eligibility.
param enableFreeTier bool = false
@minValue(400)
param sharedThroughput int = 400
@allowed(['Continuous', 'Periodic'])
param backupPolicyType string = 'Continuous'
@allowed(['Continuous7Days', 'Continuous30Days'])
param continuousBackupTier string = 'Continuous7Days'
@minValue(8)
@maxValue(720)
param periodicBackupRetentionHours int = 168
@minValue(60)
param periodicBackupIntervalMinutes int = 240
param privateEndpointsSubnetId string = ''
param cosmosPrivateDnsZoneId string = ''
param disablePublicNetworkAccess bool?

var profile = resolveProfile(inputs.global.environment)
var privateProfile = profile.privateNetworkingRequired
var disablePublicNetworkAccessEffective = disablePublicNetworkAccess ?? profile.disableCosmosPublicNetwork
var hasPrivateEndpointInputs = !empty(privateEndpointsSubnetId) && !empty(cosmosPrivateDnsZoneId)
var devPrivateConflict = !privateProfile && (!empty(privateEndpointsSubnetId) || !empty(cosmosPrivateDnsZoneId) || disablePublicNetworkAccessEffective)
var missingPrivateInputs = privateProfile && !hasPrivateEndpointInputs
var publicFallback = privateProfile && !disablePublicNetworkAccessEffective
var privateGuard = devPrivateConflict
  ? fail('Dev profile must not create a Cosmos private endpoint or disable Cosmos public network access.')
  : missingPrivateInputs
      ? fail('Private profiles require Cosmos private subnet and private DNS zone IDs; refusing public fallback.')
      : publicFallback ? fail('Private profiles must disable Cosmos public network access.') : ''
var guardSuffix = take(privateGuard, 0)
var usePrivateEndpoint = privateProfile && hasPrivateEndpointInputs && disablePublicNetworkAccessEffective

type containerDefinition = {
  name: string
  pk: string
  vector: bool?
  ttl: int?
}

var containers containerDefinition[] = [
  { name: 'households', pk: '/id' }
  { name: 'instance', pk: '/id' }
  { name: 'chronicles', pk: '/householdId' }
  { name: 'contributors', pk: '/householdId' }
  { name: 'invites', pk: '/householdId' }
  { name: 'prompts', pk: '/chronicleId' }
  { name: 'memories', pk: '/chronicleId', vector: true }
  { name: 'transcripts', pk: '/chronicleId' }
  { name: 'flags', pk: '/chronicleId' }
  { name: 'aliasHistory', pk: '/chronicleId' }
  { name: 'digests', pk: '/chronicleId' }
  // Change-feed processor leases for the memories trigger. The partition key
  // must be /id; the extension can create it, but IaC owns the container shape.
  { name: 'leases', pk: '/id' }
  { name: 'consumerEvents', pk: '/consumer', ttl: 2592000 }
]

var cosmosDataContributorRoleId = '00000000-0000-0000-0000-000000000002'
var nonProdProfile = profile.environment == 'dev' || profile.environment == 'staging'
var dataRoleExtraPrincipals = union(
  empty(inputs.global.developerPrincipalObjectId) ? [] : [inputs.global.developerPrincipalObjectId],
  (nonProdProfile && !empty(deploymentPrincipalObjectId)) ? [deploymentPrincipalObjectId] : [],
  (nonProdProfile && !empty(signedInPrincipalObjectId)) ? [signedInPrincipalObjectId] : []
)
var dataRolePrincipalIds = empty(dataRoleExtraPrincipals)
  ? identityPrincipalIds
  : union(identityPrincipalIds, dataRoleExtraPrincipals)

resource account 'Microsoft.DocumentDB/databaseAccounts@2025-10-15' = {
  name: '${inputs.global.cosmosAccountName}${guardSuffix}'
  location: inputs.global.location
  tags: inputs.tags
  kind: 'GlobalDocumentDB'
  identity: {
    type: 'SystemAssigned'
  }
  properties: {
    capabilities: cosmosMode == 'serverless' ? [{ name: 'EnableServerless' }] : []
    enableFreeTier: cosmosMode == 'provisioned' && enableFreeTier
    consistencyPolicy: { defaultConsistencyLevel: 'Session' }
    databaseAccountOfferType: 'Standard'
    backupPolicy: backupPolicyType == 'Continuous'
      ? {
          type: 'Continuous'
          continuousModeProperties: {
            tier: continuousBackupTier
          }
        }
      : {
          type: 'Periodic'
          periodicModeProperties: {
            backupIntervalInMinutes: periodicBackupIntervalMinutes
            backupRetentionIntervalInHours: periodicBackupRetentionHours
            backupStorageRedundancy: 'Local'
          }
        }
    // Keyless: the API authenticates with its user-assigned identity via the
    // data-plane role below. Without this the account key still works and
    // nothing actually forces clients off keys.
    disableLocalAuth: true
    publicNetworkAccess: usePrivateEndpoint && disablePublicNetworkAccessEffective ? 'Disabled' : 'Enabled'
    locations: [{ locationName: inputs.global.location, failoverPriority: 0 }]
  }
}

resource database 'Microsoft.DocumentDB/databaseAccounts/sqlDatabases@2025-10-15' = {
  parent: account
  name: inputs.global.cosmosDatabase
  properties: union(
    {
      resource: {
        id: inputs.global.cosmosDatabase
      }
    },
    cosmosMode == 'provisioned'
      ? {
          options: {
            throughput: sharedThroughput
          }
        }
      : {}
  )
}

resource containersLoop 'Microsoft.DocumentDB/databaseAccounts/sqlDatabases/containers@2025-10-15' = [
  for c in containers: {
    parent: database
    name: c.name
    properties: {
      resource: union(
        union(
          {
            id: c.name
            partitionKey: {
              paths: [c.pk]
              kind: 'Hash'
            }
          },
          c.?ttl != null ? { defaultTtl: c.?ttl } : {}
        ),
        (c.?vector ?? false)
          ? {
              indexingPolicy: {
                indexingMode: 'consistent'
                includedPaths: [{ path: '/*' }]
                excludedPaths: [{ path: '/"_etag"/?' }, { path: '/embedding/*' }]
                vectorIndexes: [
                  {
                    path: '/embedding'
                    type: 'quantizedFlat'
                  }
                ]
              }
              vectorEmbeddingPolicy: {
                vectorEmbeddings: [
                  {
                    path: '/embedding'
                    dataType: 'float32'
                    distanceFunction: 'cosine'
                    dimensions: 1536
                  }
                ]
              }
            }
          : {}
      )
    }
  }
]

// Cosmos data-plane roles are defined under the account (<account>/sqlRoleDefinitions/...), not under Microsoft.Authorization, so
// they cannot use subscriptionResourceId() the way ordinary role assignments do.
//
// 00000000-0000-0000-0000-000000000002 = Built-in Data **Contributor**.
// …0001 is Built-in Data **Reader**, which is easy to mistake for it: the ids
// differ by one character and neither ARM nor the SDK complains. With …0001
// every read succeeds and every write fails `Forbidden … items/upsert`, which
// reads like a missing role assignment while the assignment is right there in
// `az cosmosdb sql role assignment list`. Verify with
// `az cosmosdb sql role definition list --query "[].{name:name, kind:properties.roleName}"`.
//
// Scoped to the database rather than the account so a future second database
// is not implicitly readable.

resource dataRoles 'Microsoft.DocumentDB/databaseAccounts/sqlRoleAssignments@2025-10-15' = [
  for principal in dataRolePrincipalIds: {
    parent: account
    name: guid(database.id, principal, cosmosDataContributorRoleId)
    properties: {
      roleDefinitionId: '${account.id}/sqlRoleDefinitions/${cosmosDataContributorRoleId}'
      principalId: principal
      scope: '${account.id}/dbs/${database.name}'
    }
  }
]

module privateEndpoint './private-endpoint.bicep' = if (usePrivateEndpoint) {
  name: '${deployment().name}-cosmos-pe'
  params: {
    name: 'pe-${account.name}'
    location: inputs.global.location
    tags: inputs.tags
    subnetId: privateEndpointsSubnetId
    privateDnsZoneId: cosmosPrivateDnsZoneId
    serviceId: account.id
    groupId: 'Sql'
  }
}

output accountName string = account.name
output accountEndpoint string = account.properties.documentEndpoint
output databaseName string = database.name
output databaseResourceId string = database.id
output mode string = cosmosMode
output freeTierEnabled bool = cosmosMode == 'provisioned' && enableFreeTier
output sharedThroughput int = cosmosMode == 'provisioned' ? sharedThroughput : 0
output backupPolicyType string = backupPolicyType
output continuousBackupTier string = backupPolicyType == 'Continuous' ? continuousBackupTier : ''
output publicNetworkAccess string = usePrivateEndpoint && disablePublicNetworkAccessEffective ? 'Disabled' : 'Enabled'
