@description('Deployment profile identity. dev is the low-cost public-network profile; staging/test/prod keep private production-like networking. test is retained for legacy deployments.')
@export()
type EnvironmentType = 'dev' | 'staging' | 'test' | 'prod'

@description('Central resolved deployment profile contract. Keep aligned with tools/memwell-cli/internal/config/profile.go.')
@export()
type EnvironmentProfile = {
  environment: EnvironmentType
  networkEnabled: bool
  privateNetworkingRequired: bool
  disableCosmosPublicNetwork: bool
  lifecycle: 'disposable' | 'protected' | 'persistent'
  dataClass: 'synthetic' | 'family'
  monitoringRetentionDays: int
  storageSoftDeleteRetentionDays: int
  derivedCoolAfterDays: int
  derivedColdAfterDays: int
  tempUploadsRetentionDays: int
}

@export()
func resolveProfile(environment EnvironmentType) EnvironmentProfile =>
  environment == 'dev'
    ? {
        environment: 'dev'
        networkEnabled: false
        privateNetworkingRequired: false
        disableCosmosPublicNetwork: false
        lifecycle: 'disposable'
        dataClass: 'synthetic'
        monitoringRetentionDays: 30
        storageSoftDeleteRetentionDays: 30
        derivedCoolAfterDays: 7
        derivedColdAfterDays: 30
        tempUploadsRetentionDays: 1
      }
    : environment == 'staging'
        ? {
            environment: 'staging'
            networkEnabled: true
            privateNetworkingRequired: true
            disableCosmosPublicNetwork: true
            lifecycle: 'protected'
            dataClass: 'synthetic'
            monitoringRetentionDays: 30
            storageSoftDeleteRetentionDays: 30
            derivedCoolAfterDays: 30
            derivedColdAfterDays: 180
            tempUploadsRetentionDays: 7
          }
        : {
            environment: environment
            networkEnabled: true
            privateNetworkingRequired: true
            disableCosmosPublicNetwork: true
            lifecycle: 'persistent'
            dataClass: 'family'
            monitoringRetentionDays: 90
            storageSoftDeleteRetentionDays: 30
            derivedCoolAfterDays: 30
            derivedColdAfterDays: 180
            tempUploadsRetentionDays: 7
          }

@export()
func classificationTags(baseName string, environment EnvironmentType) object => {
  Environment: environment
  BaseName: baseName
  Lifecycle: resolveProfile(environment).lifecycle
  DataClass: resolveProfile(environment).dataClass
}

@export()
type SecretKeys = {
  @description('Key used for Postgres connection string')
  postgres: string
}

@export()
type GlobalInputs = {
  @description('Cosmos Account Name')
  cosmosAccountName: string
  @description('Name of Key Vault')
  keyVaultName: string

  @description('The location of the resources.')
  location: string
  @description('The base name for all resources.')
  baseName: string
  @description('The environment name.')
  environment: EnvironmentType
  @description('Client IP for Postgres access.')
  postgresClientIp: string
  @description('Cosmos database name.')
  cosmosDatabase: string
  @description('Object id of a developer principal granted Cosmos data-plane access for local tooling. Pass an empty string to skip the grant.')
  developerPrincipalObjectId: string

  @description('Collection of keys used in Key Vault')
  keys: SecretKeys
}
