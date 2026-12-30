@description('Static Web App hosting SKU. Free is the default target; use Standard only for an owner-approved documented blocker.')
@allowed(['Free', 'Standard'])
param sku string = 'Free'
param name string
param location string
param tags object = {}

// SWA Free rejects any identity block, including type None. Evaluating
// identity to null makes ARM omit the property for Free while Standard keeps
// SystemAssigned.
var identity = sku == 'Free'
  ? null
  : {
      type: 'SystemAssigned'
    }

resource swa 'Microsoft.Web/staticSites@2023-12-01' = {
  name: name
  location: location
  sku: {
    name: sku
    tier: sku
  }
  identity: identity
  tags: tags
  properties: {}
}

output appUrl string = 'https://${swa.properties.defaultHostname}'
output sku string = swa.sku.name
