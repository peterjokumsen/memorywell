import { ResourceGroupInputs } from './_types.bicep'
import { resolveProfile } from '../_types.bicep'

param inputs ResourceGroupInputs
param administratorLogin string
@secure()
param administratorPassword string
@minValue(7)
@maxValue(35)
param backupRetentionDays int = 7
param privateEndpointsSubnetId string = ''
param postgresPrivateDnsZoneId string = ''
param enablePrivateEndpoint bool = false

var profile = resolveProfile(inputs.global.environment)
var devPrivateConflict = profile.environment == 'dev' && (enablePrivateEndpoint || !empty(privateEndpointsSubnetId) || !empty(postgresPrivateDnsZoneId))
var missingPrivateInputs = enablePrivateEndpoint && (!profile.privateNetworkingRequired || empty(privateEndpointsSubnetId) || empty(postgresPrivateDnsZoneId))
var privateGuard = devPrivateConflict
  ? fail('Dev profile must not create a PostgreSQL private endpoint.')
  : missingPrivateInputs
      ? fail('PostgreSQL private endpoint requires private profile, subnet ID and private DNS zone ID; refusing public fallback.')
      : ''
var guardSuffix = take(privateGuard, 0)
var usePrivateEndpoint = profile.privateNetworkingRequired && enablePrivateEndpoint && !empty(privateEndpointsSubnetId) && !empty(postgresPrivateDnsZoneId)

// Flexible Server built-in pooler on PG14+, small max_connections on a 2-vCPU B1ms, Phase 3 opening one pool per agent container
resource server 'Microsoft.DBforPostgreSQL/flexibleServers@2025-08-01' = {
  name: 'pg-${inputs.global.baseName}-${inputs.global.environment}${guardSuffix}'
  location: inputs.global.location
  tags: inputs.tags
  sku: {
    name: 'Standard_B1ms'
    tier: 'Burstable'
  }
  identity: {
    type: 'SystemAssigned'
  }
  properties: {
    version: '16'
    administratorLogin: administratorLogin
    administratorLoginPassword: administratorPassword
    storage: {
      storageSizeGB: 32
      autoGrow: 'Disabled'
    }
    highAvailability: {
      mode: 'Disabled'
    }
    backup: {
      backupRetentionDays: backupRetentionDays
    }
    network: {
      publicNetworkAccess: usePrivateEndpoint ? 'Disabled' : 'Enabled'
    }
  }
}

resource database 'Microsoft.DBforPostgreSQL/flexibleServers/databases@2025-08-01' = {
  parent: server
  name: 'memorywell'
  properties: {
    charset: 'UTF8'
    collation: 'en_US.utf8'
  }
}

resource azureExtensions 'Microsoft.DBforPostgreSQL/flexibleServers/configurations@2025-08-01' = {
  parent: server
  name: 'azure.extensions'
  dependsOn: [database]
  properties: {
    value: 'vector'
    source: 'user-override'
  }
}

resource clientFirewallRule 'Microsoft.DBforPostgreSQL/flexibleServers/firewallRules@2025-08-01' = if (!usePrivateEndpoint && !empty(inputs.global.postgresClientIp)) {
  parent: server
  name: 'allow-client'
  dependsOn: [azureExtensions]
  properties: {
    startIpAddress: inputs.global.postgresClientIp
    endIpAddress: inputs.global.postgresClientIp
  }
}

module privateEndpoint './private-endpoint.bicep' = if (usePrivateEndpoint) {
  dependsOn: [azureExtensions]
  name: '${deployment().name}-postgres-pe'
  params: {
    name: 'pe-${server.name}'
    location: inputs.global.location
    tags: inputs.tags
    subnetId: privateEndpointsSubnetId
    privateDnsZoneId: postgresPrivateDnsZoneId
    serviceId: server.id
    groupId: 'postgresqlServer'
  }
}

output serverName string = server.name
output serverFqdn string = server.properties.fullyQualifiedDomainName
output databaseName string = database.name
output publicNetworkAccess string = usePrivateEndpoint ? 'Disabled' : 'Enabled'

// A postgresql:// URL, not a key=value `Host=…;Port=…` connection string. psycopg3 accepts
// only a URI or libpq keyword/value conninfo (`host=`, `dbname=`, …); handed the
// ADO string it fails with `invalid connection option "Host"`. The URL also
// matches how the value is used everywhere: `psycopg.connect(URL)`.
//
// uriComponentToString() percent-encodes login and password. The password comes
// from .env, so it can hold `@ : / ? #` — unescaped those truncate the URL into
// a wrong host and a silent auth failure rather than an error at parse time.
// sslmode=require states what the server enforces anyway: Azure PG rejects
// non-TLS connections, and psycopg's `prefer` default leaves that to negotiation.
@secure()
output connectionString string = 'postgresql://${uriComponentToString(administratorLogin)}:${uriComponentToString(administratorPassword)}@${server.properties.fullyQualifiedDomainName}:5432/${database.name}?sslmode=require'
