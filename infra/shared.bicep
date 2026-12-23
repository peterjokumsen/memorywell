// Shared resources (budget and any legacy shared resources) living in
// rg-<base>-shared. Deployed once via `memwell provision shared`; env
// deployments reference shared dependencies instead of owning them.
targetScope = 'subscription'

param location string
param baseName string
param sharedResourceGroupName string
param budgetAmount int = 50
param budgetContactEmails array = []
param budgetContactRoles array = []
param budgetThresholds array = [50, 80, 100]
param budgetForecastThresholds array = [100]

var tags = {
  BaseName: baseName
  Lifecycle: 'persistent'
  DataClass: 'shared'
}

// Shared resource group for resources that can be shared between environments.
resource sharedRg 'Microsoft.Resources/resourceGroups@2025-04-01' = {
  name: sharedResourceGroupName
  location: location
  tags: tags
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
