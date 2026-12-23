// Shared resources (ACR, future App Config) living in rg-<base>-shared.
// Deployed once via scripts/provision-shared.sh; env deployments reference
// the resources here as `existing` instead of owning them.
targetScope = 'subscription'

param location string
param baseName string
param sharedResourceGroupName string
param budgetAmount int = 50
param budgetContactEmails array = []
param budgetContactRoles array = []
param budgetThresholds array = [50, 80, 100]
param budgetForecastThresholds array = [100]
param deployAcr bool = false

var tags = {
  BaseName: baseName
  Lifecycle: 'persistent'
  DataClass: 'shared'
}

var registryName = toLower(replace('acr${baseName}', '-', ''))

// Shared resource group for resources that can be shared between environments.
resource sharedRg 'Microsoft.Resources/resourceGroups@2025-04-01' = {
  name: sharedResourceGroupName
  location: location
  tags: tags
}

module acr './modules/acr.bicep' = if (deployAcr) {
  name: '${deployment().name}-acr'
  scope: sharedRg
  params: {
    location: location
    registryName: registryName
    tags: tags
  }
}

module budget './modules/budget.bicep' = {
  name: '${deployment().name}-budget'
  params: {
    name: 'budget-${baseName}-shared'
    amount: budgetAmount
    contactEmails: budgetContactEmails
    contactRoles: budgetContactRoles
    thresholds: budgetThresholds
    forecastThresholds: budgetForecastThresholds
  }
}

output registryName string = deployAcr ? (acr.?outputs.registryName ?? '') : ''
output loginServer string = deployAcr ? (acr.?outputs.loginServer ?? '') : ''
