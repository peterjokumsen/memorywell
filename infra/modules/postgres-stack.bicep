import { ResourceGroupInputs } from './_types.bicep'

targetScope = 'resourceGroup'

// Optional PostgreSQL mirror stack. Keeping server and DSN secret together lets
// the secure connection string flow directly from the module into Key Vault
// when ENABLE_POSTGRES is enabled, without exposing it as a deployment output.
param inputs ResourceGroupInputs
param postgresKeyName string
@secure()
param administratorPassword string
@minValue(7)
@maxValue(35)
param backupRetentionDays int = 7
param privateEndpointsSubnetId string = ''
param postgresPrivateDnsZoneId string = ''
param enablePrivateEndpoint bool = false

module server './postgres.bicep' = {
  name: 'postgres'
  params: {
    inputs: inputs
    administratorLogin: 'memwelladmin'
    administratorPassword: administratorPassword
    backupRetentionDays: backupRetentionDays
    privateEndpointsSubnetId: privateEndpointsSubnetId
    postgresPrivateDnsZoneId: postgresPrivateDnsZoneId
    enablePrivateEndpoint: enablePrivateEndpoint
  }
}

module dsn './secret.bicep' = {
  name: 'postgres-conn'
  params: {
    inputs: inputs
    secretName: postgresKeyName
    secretValue: server.outputs.connectionString
  }
}

output serverName string = server.outputs.serverName
output publicNetworkAccess string = server.outputs.publicNetworkAccess
