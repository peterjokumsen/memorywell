using './shared.bicep'
param baseName = readEnvironmentVariable('BASE_NAME', 'memwell')
param location = readEnvironmentVariable('LOCATION', 'westeurope')
param sharedResourceGroupName = readEnvironmentVariable('SHARED_RG_NAME', '')
param budgetAmount = int(readEnvironmentVariable('BUDGET_AMOUNT', '50'))
param budgetContactEmails = []
param budgetContactRoles = []
param budgetThresholds = [50, 80, 100]
param budgetForecastThresholds = [100]
param deployAcr = readEnvironmentVariable('DEPLOY_ACR', 'false') == 'true'
