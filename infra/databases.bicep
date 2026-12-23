import { GlobalInputs, EnvironmentType } from './_types.bicep'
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
param disableCosmosPublicNetworkAccess bool = true
param enablePostgres bool = false
param enablePostgresPrivateEndpoint bool = false
param enableKeyVaultPrivateEndpoint bool = false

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

var tags = {
  Environment: environment
  BaseName: baseName
  Lifecycle: environment == 'dev' ? 'disposable' : 'persistent'
  DataClass: environment == 'dev' ? 'synthetic' : 'family'
}
var inputs ResourceGroupInputs = { global: globalInputs, resourceGroupName: resourceGroupName, tags: tags }

resource rg 'Microsoft.Resources/resourceGroups@2025-04-01' existing = { name: resourceGroupName }

param identityPrincipalIds array

module keyVault './modules/key-vault.bicep' = {
  name: '${deployment().name}-keyvault'
  scope: rg
  params: {
    inputs: inputs
    identityPrincipalIds: identityPrincipalIds
    privateEndpointsSubnetId: privateEndpointsSubnetId
    keyVaultPrivateDnsZoneId: keyVaultPrivateDnsZoneId
    enablePrivateEndpoint: enableKeyVaultPrivateEndpoint
  }
}

module cosmos './modules/cosmos.bicep' = {
  name: '${deployment().name}-cosmos'
  scope: rg
  params: {
    inputs: inputs
    identityPrincipalIds: identityPrincipalIds
    cosmosMode: cosmosMode
    enableFreeTier: enableFreeTier
    sharedThroughput: cosmosSharedThroughput
    backupPolicyType: cosmosBackupPolicyType
    continuousBackupTier: cosmosContinuousBackupTier
    privateEndpointsSubnetId: privateEndpointsSubnetId
    cosmosPrivateDnsZoneId: cosmosPrivateDnsZoneId
    disablePublicNetworkAccess: disableCosmosPublicNetworkAccess
  }
}

module postgresStack './modules/postgres-stack.bicep' = if (enablePostgres) {
  name: '${deployment().name}-postgres-stack'
  scope: rg
  params: {
    inputs: inputs
    postgresKeyName: postgresKeyName
    administratorPassword: postgresAdministratorPassword
    backupRetentionDays: postgresBackupRetentionDays
    privateEndpointsSubnetId: privateEndpointsSubnetId
    postgresPrivateDnsZoneId: postgresPrivateDnsZoneId
    enablePrivateEndpoint: enablePostgresPrivateEndpoint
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
