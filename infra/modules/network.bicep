import { ResourceGroupInputs } from './_types.bicep'

param inputs ResourceGroupInputs
param vnetAddressPrefix string = '10.20.0.0/16'
param containerAppsSubnetPrefix string = '10.20.0.0/23'
param privateEndpointsSubnetPrefix string = '10.20.4.0/24'
param coreFunctionsSubnetPrefix string = '10.20.5.0/24'
param bffFunctionsSubnetPrefix string = '10.20.6.0/24'
param enablePostgres bool = false
param enablePostgresPrivateEndpoint bool = false
param enableKeyVaultPrivateEndpoint bool = false

var usePostgresPrivateNetworking = enablePostgres && enablePostgresPrivateEndpoint
var useKeyVaultPrivateNetworking = enableKeyVaultPrivateEndpoint

resource vnet 'Microsoft.Network/virtualNetworks@2024-05-01' = {
  name: 'vnet-${inputs.global.baseName}-${inputs.global.environment}'
  location: inputs.global.location
  tags: inputs.tags
  properties: {
    addressSpace: {
      addressPrefixes: [
        vnetAddressPrefix
      ]
    }
  }
}

resource containerAppsSubnet 'Microsoft.Network/virtualNetworks/subnets@2024-05-01' = {
  parent: vnet
  name: 'snet-containerapps'
  properties: {
    addressPrefix: containerAppsSubnetPrefix
    delegations: [
      {
        name: 'containerapps'
        properties: {
          serviceName: 'Microsoft.App/environments'
        }
      }
    ]
  }
}

resource privateEndpointsSubnet 'Microsoft.Network/virtualNetworks/subnets@2024-05-01' = {
  parent: vnet
  name: 'snet-private-endpoints'
  properties: {
    addressPrefix: privateEndpointsSubnetPrefix
    privateEndpointNetworkPolicies: 'Disabled'
  }
}

resource coreFunctionsSubnet 'Microsoft.Network/virtualNetworks/subnets@2024-05-01' = {
  parent: vnet
  name: 'snet-functions'
  properties: {
    addressPrefix: coreFunctionsSubnetPrefix
    delegations: [
      {
        name: 'functions'
        properties: {
          serviceName: 'Microsoft.Web/serverFarms'
        }
      }
    ]
  }
}

resource bffFunctionsSubnet 'Microsoft.Network/virtualNetworks/subnets@2024-05-01' = {
  parent: vnet
  name: 'snet-bff-functions'
  properties: {
    addressPrefix: bffFunctionsSubnetPrefix
    delegations: [
      {
        name: 'bff-functions'
        properties: {
          serviceName: 'Microsoft.Web/serverFarms'
        }
      }
    ]
  }
}

resource cosmosDnsZone 'Microsoft.Network/privateDnsZones@2024-06-01' = {
  name: 'privatelink.documents.azure.com'
  location: 'global'
  tags: inputs.tags
}

// Private DNS zones are created only for endpoints enabled in this
// environment. Service Bus and Blob have no private endpoints in the default
// topology, so their zones are not provisioned.
resource postgresDnsZone 'Microsoft.Network/privateDnsZones@2024-06-01' = if (usePostgresPrivateNetworking) {
  name: 'privatelink.postgres.database.azure.com'
  location: 'global'
  tags: inputs.tags
}

resource keyVaultDnsZone 'Microsoft.Network/privateDnsZones@2024-06-01' = if (useKeyVaultPrivateNetworking) {
  name: 'privatelink.vaultcore.azure.net'
  location: 'global'
  tags: inputs.tags
}

resource cosmosDnsLink 'Microsoft.Network/privateDnsZones/virtualNetworkLinks@2024-06-01' = {
  parent: cosmosDnsZone
  name: '${inputs.global.baseName}-${inputs.global.environment}-vnet'
  location: 'global'
  tags: inputs.tags
  properties: {
    virtualNetwork: {
      id: vnet.id
    }
    registrationEnabled: false
  }
}

resource postgresDnsLink 'Microsoft.Network/privateDnsZones/virtualNetworkLinks@2024-06-01' = if (usePostgresPrivateNetworking) {
  parent: postgresDnsZone
  name: '${inputs.global.baseName}-${inputs.global.environment}-vnet'
  location: 'global'
  tags: inputs.tags
  properties: {
    virtualNetwork: {
      id: vnet.id
    }
    registrationEnabled: false
  }
}

resource keyVaultDnsLink 'Microsoft.Network/privateDnsZones/virtualNetworkLinks@2024-06-01' = if (useKeyVaultPrivateNetworking) {
  parent: keyVaultDnsZone
  name: '${inputs.global.baseName}-${inputs.global.environment}-vnet'
  location: 'global'
  tags: inputs.tags
  properties: {
    virtualNetwork: {
      id: vnet.id
    }
    registrationEnabled: false
  }
}

output vnetId string = vnet.id
output vnetName string = vnet.name
output containerAppsSubnetId string = containerAppsSubnet.id
output privateEndpointsSubnetId string = privateEndpointsSubnet.id
output coreFunctionsSubnetId string = coreFunctionsSubnet.id
output bffFunctionsSubnetId string = bffFunctionsSubnet.id
output cosmosPrivateDnsZoneId string = cosmosDnsZone.id
output postgresPrivateDnsZoneId string = usePostgresPrivateNetworking ? postgresDnsZone.id : ''
output keyVaultPrivateDnsZoneId string = useKeyVaultPrivateNetworking ? keyVaultDnsZone.id : ''
