import { ResourceGroupInputs } from './_types.bicep'

param inputs ResourceGroupInputs
param managedEnvironmentId string
param containerAppsSubnetId string = ''
param identityId string
param identityClientId string
param acrLoginServer string
@allowed(['acr', 'ghcr'])
param registryType string = 'ghcr'
param ghcrUsername string = ''
param ghcrTokenSecretName string = 'ghcr-token'
param monitorCustomerId string
param monitorWorkspaceId string
param monitorApiVersion string
param appInsightsConnectionString string = ''
param env {
  cosmosDatabase: string
  cosmosEndpoint: string
  keyVaultUri: string
  postgresConnKey: string
  corsAllowedOrigins: string
  eventGridDomainEndpoint: string
}

var postgresSecrets = inputs.global.mode == 'container-apps'
  ? []
  : [
      {
        name: env.postgresConnKey
        keyVaultUrl: '${env.keyVaultUri}secrets/${env.postgresConnKey}'
        identity: identityId
      }
    ]

var ghcrSecrets = inputs.global.mode == 'container-apps' || registryType != 'ghcr'
  ? []
  : [
      {
        name: ghcrTokenSecretName
        keyVaultUrl: '${env.keyVaultUri}secrets/${ghcrTokenSecretName}'
        identity: identityId
      }
    ]

var secrets = concat(postgresSecrets, ghcrSecrets)

var registries = registryType == 'ghcr'
  ? [
      {
        server: 'ghcr.io'
        username: ghcrUsername
        passwordSecretRef: ghcrTokenSecretName
      }
    ]
  : [
      {
        server: acrLoginServer
        identity: identityId
      }
    ]

var environmentVariables = inputs.global.mode == 'container-apps'
  ? []
  : [
      { name: 'APPLICATIONINSIGHTS_CONNECTION_STRING', value: appInsightsConnectionString }
      { name: 'COSMOS_ENDPOINT', value: env.cosmosEndpoint }
      { name: 'COSMOS_DATABASE', value: env.cosmosDatabase }
      { name: 'CORS_ALLOWED_ORIGINS', value: env.corsAllowedOrigins }
      { name: 'AZURE_CLIENT_ID', value: identityClientId }
      { name: 'OTEL_SERVICE_NAME', value: 'memorywell-api' }
      { name: 'DEPLOYMENT_ENVIRONMENT', value: inputs.global.environment }
      { name: 'OTEL_TRACES_SAMPLER_ARG', value: inputs.global.environment == 'dev' ? '1.0' : '0.25' }
      {
        name: 'Logging__LogLevel__Default'
        value: inputs.global.environment == 'dev' ? 'Information' : 'Warning'
      }
      { name: 'Logging__LogLevel__MemoryWell', value: 'Information' }
      { name: 'EVENT_GRID_DOMAIN_ENDPOINT', value: env.eventGridDomainEndpoint }
      {
        name: 'POSTGRES_CONNECTION_STRING'
        secretRef: env.postgresConnKey
      }
    ]

resource managedEnvironment 'Microsoft.App/managedEnvironments@2025-07-01' = {
  name: 'managed-env-${inputs.global.baseName}-${inputs.global.environment}'
  location: inputs.global.location
  tags: inputs.tags
  properties: {
    vnetConfiguration: empty(containerAppsSubnetId)
      ? null
      : {
          infrastructureSubnetId: containerAppsSubnetId
          internal: false
        }
    appLogsConfiguration: {
      destination: 'log-analytics'
      logAnalyticsConfiguration: {
        customerId: monitorCustomerId
        sharedKey: listKeys(monitorWorkspaceId, monitorApiVersion).primarySharedKey
      }
    }
  }
}

resource containerApp 'Microsoft.App/containerApps@2025-07-01' = {
  name: 'ca-${inputs.global.baseName}-${inputs.global.environment}'
  location: inputs.global.location
  tags: inputs.tags
  identity: {
    type: 'UserAssigned'
    userAssignedIdentities: {
      '${identityId}': {}
    }
  }
  properties: {
    managedEnvironmentId: managedEnvironmentId
    configuration: {
      ingress: {
        external: true
        targetPort: 8000
        transport: 'Auto'
      }
      registries: registries
      // keyVaultUrl must be the full secret URI
      // (https://<vault>.vault.azure.net/secrets/<name>), not the bare vault
      // URI: Container Apps rejects a vault-level URL outright. vaultUri already
      // ends in '/', so this appends `secrets/<name>` with no separator.
      secrets: secrets
    }
    template: {
      scale: {
        minReplicas: 0
        maxReplicas: 1
      }
      containers: [
        {
          name: 'ca-c-${inputs.global.baseName}-${inputs.global.environment}'
          image: inputs.global.containerImage
          resources: {
            cpu: json('0.25')
            memory: '0.5Gi'
          }
          env: environmentVariables
        }
      ]
    }
  }
}

output fqdn string = containerApp.properties.configuration.ingress.fqdn
output appName string = containerApp.name
