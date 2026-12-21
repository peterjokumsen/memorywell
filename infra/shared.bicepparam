using './shared.bicep'
param baseName = readEnvironmentVariable('BASE_NAME', 'memwell')
param location = readEnvironmentVariable('LOCATION', 'westeurope')
param sharedResourceGroupName = readEnvironmentVariable('SHARED_RG_NAME', '')
param budgetAmount = int(readEnvironmentVariable('BUDGET_AMOUNT', '50'))
param budgetContactEmails = []
param deployAcr = readEnvironmentVariable('DEPLOY_ACR', 'true') == 'true'
