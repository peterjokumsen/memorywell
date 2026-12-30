@description('Static Web App hosting SKU. Free is the default target; use Standard only for an owner-approved documented blocker.')
@allowed(['Free', 'Standard'])
param sku string = 'Free'
param name string
param location string
param tags object = {}

var isFree = sku == 'Free'

// SWA Free rejects any identity block, including type None, so keep separate
// Free and Standard declarations and attach SystemAssigned only to Standard.
resource swaFree 'Microsoft.Web/staticSites@2023-12-01' = if (isFree) {
  name: name
  location: location
  sku: {
    name: sku
    tier: sku
  }
  tags: tags
  properties: {}
}

resource swaStandard 'Microsoft.Web/staticSites@2023-12-01' = if (!isFree) {
  name: name
  location: location
  sku: {
    name: sku
    tier: sku
  }
  identity: {
    type: 'SystemAssigned'
  }
  tags: tags
  properties: {}
}

output appUrl string = isFree
  ? 'https://${swaFree!.properties.defaultHostname}'
  : 'https://${swaStandard!.properties.defaultHostname}'
output sku string = isFree ? swaFree!.sku.name : swaStandard!.sku.name
