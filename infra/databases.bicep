import { GlobalInputs, EnvironmentType, classificationTags, resolveProfile } from './_types.bicep'
import { ResourceGroupInputs } from './modules/_types.bicep'

targetScope = 'subscription'

param location string
param baseName string
param environment EnvironmentType
param resourceGroupName string
param keyVaultName string
param cosmosAccountName string
param cosmosDatabase string
param postgresKeyName string = 'postgres'
param postgresClientIp string = ''
@secure()
param postgresAdministratorPassword string = ''
param developerPrincipalObjectId string = ''
param deploymentPrincipalObjectId string = ''
param signedInPrincipalObjectId string = ''
@allowed(['serverless', 'provisioned'])
param cosmosMode string = 'serverless'
param enableFreeTier bool = false
@minValue(400)
param cosmosSharedThroughput int = 400
@minValue(7)
@maxValue(35)
param postgresBackupRetentionDays int = 7
@allowed(['Continuous', 'Periodic'])
param cosmosBackupPolicyType string = 'Continuous'
@allowed(['Continuous7Days', 'Continuous30Days'])
param cosmosContinuousBackupTier string = 'Continuous7Days'
param privateEndpointsSubnetId string = ''
param cosmosPrivateDnsZoneId string = ''
param postgresPrivateDnsZoneId string = ''
param keyVaultPrivateDnsZoneId string = ''
param disableCosmosPublicNetworkAccess bool?
param enablePostgres bool = false
param enablePostgresPrivateEndpoint bool = false
param enableKeyVaultPrivateEndpoint bool = false
param enableDevSyntheticUsers bool = false

var profile = resolveProfile(environment)
var privateProfile = profile.privateNetworkingRequired
var devProfile = environment == 'dev'
var effectiveDisableCosmosPublicNetwork = disableCosmosPublicNetworkAccess ?? profile.disableCosmosPublicNetwork
var hasCosmosPrivateInputs = !empty(privateEndpointsSubnetId) && !empty(cosmosPrivateDnsZoneId)
var hasPrivateNetworkInputs = !empty(privateEndpointsSubnetId) || !empty(cosmosPrivateDnsZoneId) || !empty(postgresPrivateDnsZoneId) || !empty(keyVaultPrivateDnsZoneId)
var devPrivateOverride = devProfile && (hasPrivateNetworkInputs || effectiveDisableCosmosPublicNetwork || enablePostgresPrivateEndpoint || enableKeyVaultPrivateEndpoint)
var missingPrivateInputs = privateProfile && !hasCosmosPrivateInputs
var publicFallbackConflict = privateProfile && !effectiveDisableCosmosPublicNetwork
var postgresEndpointWithoutDns = enablePostgresPrivateEndpoint && (!enablePostgres || !hasCosmosPrivateInputs || empty(postgresPrivateDnsZoneId))
var keyVaultEndpointWithoutDns = enableKeyVaultPrivateEndpoint && (!hasCosmosPrivateInputs || empty(keyVaultPrivateDnsZoneId))
var privateGuard = devPrivateOverride
  ? fail('Dev profile must not create private endpoints, private DNS links or disable Cosmos public network access.')
  : missingPrivateInputs
      ? fail('Private profiles require foundation privateEndpointsSubnetId and cosmosPrivateDnsZoneId; refusing public fallback.')
      : publicFallbackConflict
          ? fail('Private profiles must keep DISABLE_COSMOS_PUBLIC_NETWORK_ACCESS=true.')
          : postgresEndpointWithoutDns
              ? fail('PostgreSQL private endpoint requires enablePostgres, private subnet and postgresPrivateDnsZoneId.')
              : keyVaultEndpointWithoutDns
                  ? fail('Key Vault private endpoint requires private subnet and keyVaultPrivateDnsZoneId.')
                  : ''
var guardSuffix = take(privateGuard, 0)
var devSyntheticGuard = enableDevSyntheticUsers && !devProfile
  ? fail('enableDevSyntheticUsers is only allowed for the dev disposable/synthetic profile.')
  : ''
var devSyntheticSuffix = take(devSyntheticGuard, 0)

var globalInputs GlobalInputs = {
  cosmosAccountName: cosmosAccountName
  cosmosDatabase: cosmosDatabase
  keyVaultName: keyVaultName
  location: location
  baseName: baseName
  environment: environment
  postgresClientIp: postgresClientIp
  developerPrincipalObjectId: environment != 'dev' ? '' : developerPrincipalObjectId
  keys: { postgres: postgresKeyName }
}

var tags = classificationTags(baseName, environment)
var inputs ResourceGroupInputs = { global: globalInputs, resourceGroupName: resourceGroupName, tags: tags }

resource rg 'Microsoft.Resources/resourceGroups@2025-04-01' existing = { name: resourceGroupName }

param identityPrincipalIds array

module keyVault './modules/key-vault.bicep' = {
  name: '${deployment().name}${guardSuffix}${devSyntheticSuffix}-keyvault'
  scope: rg
  params: {
    inputs: inputs
    identityPrincipalIds: identityPrincipalIds
    deploymentPrincipalObjectId: environment != 'dev' ? deploymentPrincipalObjectId : ''
    privateEndpointsSubnetId: privateProfile ? privateEndpointsSubnetId : ''
    keyVaultPrivateDnsZoneId: privateProfile ? keyVaultPrivateDnsZoneId : ''
    enablePrivateEndpoint: privateProfile && enableKeyVaultPrivateEndpoint
  }
}

module cosmos './modules/cosmos.bicep' = {
  name: '${deployment().name}${guardSuffix}-cosmos'
  scope: rg
  params: {
    inputs: inputs
    identityPrincipalIds: identityPrincipalIds
    deploymentPrincipalObjectId: environment != 'dev' ? deploymentPrincipalObjectId : ''
    signedInPrincipalObjectId: signedInPrincipalObjectId
    cosmosMode: cosmosMode
    enableFreeTier: enableFreeTier
    sharedThroughput: cosmosSharedThroughput
    backupPolicyType: cosmosBackupPolicyType
    continuousBackupTier: cosmosContinuousBackupTier
    privateEndpointsSubnetId: privateProfile ? privateEndpointsSubnetId : ''
    cosmosPrivateDnsZoneId: privateProfile ? cosmosPrivateDnsZoneId : ''
    disablePublicNetworkAccess: privateProfile && effectiveDisableCosmosPublicNetwork
  }
}

module postgresStack './modules/postgres-stack.bicep' = if (enablePostgres) {
  name: '${deployment().name}${guardSuffix}-postgres-stack'
  scope: rg
  params: {
    inputs: inputs
    postgresKeyName: postgresKeyName
    administratorPassword: postgresAdministratorPassword
    backupRetentionDays: postgresBackupRetentionDays
    privateEndpointsSubnetId: privateProfile ? privateEndpointsSubnetId : ''
    postgresPrivateDnsZoneId: privateProfile ? postgresPrivateDnsZoneId : ''
    enablePrivateEndpoint: privateProfile && enablePostgresPrivateEndpoint
  }
  dependsOn: [keyVault]
}

output keyVaultUri string = keyVault.outputs.keyVaultUri
output cosmosAccountEndpoint string = cosmos.outputs.accountEndpoint
output cosmosDatabaseName string = cosmos.outputs.databaseName
output postgresServerName string = enablePostgres ? postgresStack!.outputs.serverName : ''
output cosmosMode string = cosmos.outputs.mode
output cosmosFreeTierEnabled bool = cosmos.outputs.freeTierEnabled
output cosmosSharedThroughput int = cosmos.outputs.sharedThroughput
output cosmosBackupPolicyType string = cosmos.outputs.backupPolicyType
output cosmosContinuousBackupTier string = cosmos.outputs.continuousBackupTier
output cosmosPublicNetworkAccess string = cosmos.outputs.publicNetworkAccess
output postgresPublicNetworkAccess string = enablePostgres ? postgresStack!.outputs.publicNetworkAccess : 'Disabled'
output keyVaultPublicNetworkAccess string = keyVault.outputs.publicNetworkAccess
