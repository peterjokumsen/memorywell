@description('Static Web App hosting SKU. Free is the default target; use Standard only for an owner-approved documented blocker.')
@allowed(['Free', 'Standard'])
param sku string = 'Free'
param name string
param location string
param tags object = {}

resource swa 'Microsoft.Web/staticSites@2023-12-01' = {
  name: name
  location: location
  sku: {
    name: sku
    tier: sku
  }
  // SWA Free rejects managed service identities; Standard already supported
  // SystemAssigned before #583, so keep that behavior only for Standard.
  identity: {
    type: sku == 'Free' ? 'None' : 'SystemAssigned'
  }
  tags: tags
  properties: {}
}

output appUrl string = 'https://${swa.properties.defaultHostname}'
output sku string = swa.sku.name
