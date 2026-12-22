import { ResourceGroupInputs } from './_types.bicep'

param inputs ResourceGroupInputs
param identityPrincipalIds string[]
param privateEndpointsSubnetId string = ''
param keyVaultPrivateDnsZoneId string = ''
param enablePrivateEndpoint bool = false

var usePrivateEndpoint = enablePrivateEndpoint && !empty(privateEndpointsSubnetId) && !empty(keyVaultPrivateDnsZoneId)

resource keyVault 'Microsoft.KeyVault/vaults@2023-07-01' = {
  // Vault name provided from input so that it has a single source of truth, for soft-delete checks etc.
  name: inputs.global.keyVaultName
  location: inputs.global.location
  tags: inputs.tags
  properties: {
    sku: {
      family: 'A'
      name: 'standard'
    }
    enableRbacAuthorization: true
    tenantId: subscription().tenantId
    enableSoftDelete: true
    enablePurgeProtection: inputs.global.environment == 'prod' ? true : null
    publicNetworkAccess: usePrivateEndpoint ? 'Disabled' : 'Enabled'
  }
}

var keyVaultSecretsRoleId = '4633458b-17de-408a-b874-0445c86b69e6'
resource secretsUser 'Microsoft.Authorization/roleAssignments@2022-04-01' = [
  for identityPrincipalId in identityPrincipalIds: {
    name: guid(keyVault.id, identityPrincipalId, keyVaultSecretsRoleId)
    scope: keyVault
    properties: {
      roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', keyVaultSecretsRoleId) // Key Vault Secrets User
      principalId: identityPrincipalId
      principalType: 'ServicePrincipal'
    }
  }
]

module privateEndpoint './private-endpoint.bicep' = if (usePrivateEndpoint) {
  name: '${deployment().name}-keyvault-pe'
  params: {
    name: 'pe-${keyVault.name}'
    location: inputs.global.location
    tags: inputs.tags
    subnetId: privateEndpointsSubnetId
    privateDnsZoneId: keyVaultPrivateDnsZoneId
    serviceId: keyVault.id
    groupId: 'vault'
  }
}

output keyVaultId string = keyVault.id
output keyVaultUri string = keyVault.properties.vaultUri
output keyVaultName string = keyVault.name

output publicNetworkAccess string = usePrivateEndpoint ? 'Disabled' : 'Enabled'
