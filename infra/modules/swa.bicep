@description('Static Web App hosting SKU. Free is the default target; use Standard only for an owner-approved documented blocker.')
@allowed(['Free', 'Standard'])
param sku string = 'Free'
param name string
param location string
param tags object = {}

// The pinned AVM module omits identity when managedIdentities is unset, which
// is required for SWA Free (Azure rejects any identity block, even type None).
module staticSite 'br:mcr.microsoft.com/bicep/avm/res/web/static-site:0.9.6' = {
  name: 'swa-${name}'
  params: {
    name: name
    location: location
    sku: sku
    tags: tags
    enableTelemetry: false
  }
}

output appUrl string = 'https://${staticSite.outputs.defaultHostname}'
output sku string = sku
