import { ResourceGroupInputs } from './_types.bicep'
import { resolveProfile } from '../_types.bicep'

param inputs ResourceGroupInputs
param identityPrincipalIds string[]
param deploymentPrincipalObjectId string = ''
param privateEndpointsSubnetId string = ''
param keyVaultPrivateDnsZoneId string = ''
param enablePrivateEndpoint bool = false

var profile = resolveProfile(inputs.global.environment)
var devPrivateConflict = profile.environment == 'dev' && (enablePrivateEndpoint || !empty(privateEndpointsSubnetId) || !empty(keyVaultPrivateDnsZoneId))
var wantsPrivateEndpoint = enablePrivateEndpoint
var missingPrivateInputs = wantsPrivateEndpoint && (!profile.privateNetworkingRequired || empty(privateEndpointsSubnetId) || empty(keyVaultPrivateDnsZoneId))
var privateGuard = devPrivateConflict
  ? fail('Dev profile must not create a Key Vault private endpoint.')
  : missingPrivateInputs
      ? fail('Key Vault private endpoint requires private profile, subnet ID and private DNS zone ID; refusing public fallback.')
      : ''
var guardSuffix = take(privateGuard, 0)
var usePrivateEndpoint = profile.privateNetworkingRequired && wantsPrivateEndpoint && !empty(privateEndpointsSubnetId) && !empty(keyVaultPrivateDnsZoneId)

resource keyVault 'Microsoft.KeyVault/vaults@2023-07-01' = {
  // Vault name provided from input so that it has a single source of truth, for soft-delete checks etc.
  name: '${inputs.global.keyVaultName}${guardSuffix}'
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
var keyVaultSecretsOfficerRoleId = 'b86a8fe4-44ce-4948-aee5-eccb2c155cd7'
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

// Scoped deployment identity for non-dev secret provisioning. Dev uses the
// operator-scoped interactive grant; staging/prod never grant interactively.
resource deploymentSecretsOfficer 'Microsoft.Authorization/roleAssignments@2022-04-01' = if (!empty(deploymentPrincipalObjectId)) {
  name: guid(keyVault.id, deploymentPrincipalObjectId, keyVaultSecretsOfficerRoleId)
  scope: keyVault
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', keyVaultSecretsOfficerRoleId) // Key Vault Secrets Officer
    principalId: deploymentPrincipalObjectId
    principalType: 'ServicePrincipal'
  }
}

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
