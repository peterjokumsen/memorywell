# Identity, delegated auth and integration grants

MemoryWell target authentication uses a dedicated **Microsoft Entra External ID
external tenant** (ADR 0008). No tenant IDs, client IDs, secrets or certificates
are committed; configure each environment separately.

## Server configuration

Set these non-secret values through deployment app settings/environment:

| Variable                         | Purpose                                                                                               |
| -------------------------------- | ----------------------------------------------------------------------------------------------------- |
| `ENTRA_EXTERNAL_ID_ISSUER`       | Exact External ID v2 issuer, e.g. `https://<tenant>.ciamlogin.com/<tenant-id>/v2.0`                   |
| `ENTRA_API_CLIENT_ID`            | API audience (API app registration client ID / App ID URI audience)                                   |
| `ENTRA_SPA_CLIENT_ID`            | Public SPA app registration client ID (browser Authorization Code + PKCE; no secret)                  |
| `ENTRA_TENANT_ID`                | Expected tenant ID (validated against `tid`)                                                          |
| `ENTRA_JWKS_URI`                 | Optional explicit JWKS URI; otherwise discovered from `<issuer>/.well-known/openid-configuration`     |
| `ENTRA_DISCOVERY_URL`            | Optional explicit OIDC discovery URL                                                                  |
| `MCP_RESOURCE_URL`               | Canonical MCP resource URL advertised in protected-resource metadata                                  |
| `MCP_AUTHORIZATION_SERVERS`      | Optional comma-separated authorization server list for MCP metadata (defaults to the Entra issuer)    |
| `INTEGRATION_ALLOWED_SCOPES`     | Optional comma-separated subset of `memory.read,memory.write,media.read,media.write,transcript.write` |
| `INTEGRATION_ALLOWED_CLIENT_IDS` | Optional comma-separated public OAuth client IDs permitted as explicit grant targets                  |
| `CORS_ALLOWED_ORIGINS`           | Explicit browser origins allowed to call the API directly (never `*`)                                 |
| `DEV_SYNTHETIC_USERS_ENABLED`    | Dev-only synthetic-header mode; rejected/ignored outside dev                                          |

Production endpoints verify `Authorization: Bearer <access token>` with PyJWT
and provider JWKS: RS256 signature, issuer, audience, tenant, expiry, `sub` and
delegated `scp`. ID tokens (no scope), app-only tokens (`idtyp=app` or
roles-only), wrong tenant/issuer/audience, expired tokens and spoofed
`x-ms-client-principal` headers are rejected. Verified identity is keyed by the
stable `(iss, sub)` pair stored as `(identityProvider, userId)`; Cosmos
membership remains authoritative on every request.

Every grant records the verified token client identifier (`azp`, falling back
to `appid`) in addition to `(iss, sub)`, household and chronicle. Authorization
requires an active, unexpired, unrevoked grant whose client identifier matches
the caller token, whose scope is allowed by current configuration, present in
the token's delegated scopes and present in the grant. Legacy or unbound grants
without a matching client identifier are rejected and must be re-consented;
they are never silently widened. Revoking one client grant does not revoke or
bypass another client grant.

## Browser OIDC implementation decision

The SPA uses a small standards-compliant OIDC authorization-code + PKCE (S256)
implementation in `libs/web-lib-auth` rather than adding a large browser SDK
dependency. It validates discovery issuer/HTTPS endpoints against the configured
authority, stores state/nonce/PKCE verifier only in session storage for the
pending redirect, validates ID token issuer/audience/authorized party/nonce/
expiry/not-before/issued-at, requires an ID token when `openid` is requested,
exchanges the code without a client secret, and fails closed on missing/expired
tokens, mismatched state/issuer or provider errors. Logout clears local tokens
and cached media object URLs before redirecting to the provider end-session
endpoint. Live tenant compatibility remains owner-gated.

## Browser OIDC

`memwell publish web` generates environment-specific `/memorywell-config.js`
(from the staged web build, never mutating source build output) which sets
`window.__MEMORYWELL_CONFIG__` before Angular boots. The config is produced from
provision outputs (`bff.functionAppFqdn`, `functions.webAppUrl`) or explicit
`MEMORYWELL_API_BASE_URL` / `MEMORYWELL_WEB_ORIGIN` HTTPS-origin overrides plus
the non-secret `ENTRA_EXTERNAL_ID_ISSUER`, `ENTRA_API_CLIENT_ID` and
`ENTRA_SPA_CLIENT_ID` variables; missing/invalid/non-HTTPS/wildcard values fail
publish closed. The generated object contains an `auth` object:

```json
{
  "apiBaseUrl": "https://bff-<name>-<env>.azurewebsites.net",
  "auth": {
    "authority": "https://<tenant>.ciamlogin.com/<tenant-id>/v2.0",
    "clientId": "<spa-public-client-id>",
    "redirectUri": "https://<web-host>/",
    "postLogoutRedirectUri": "https://<web-host>/",
    "scopes": ["openid", "profile", "offline_access", "api://<api-client-id>/access_as_user"],
    "resource": "api://<api-client-id>"
  }
}
```

The SPA performs Authorization Code + PKCE (S256) with state/nonce validation,
stores access tokens only in session memory/sessionStorage for the browser
session, preserves a safe internal return path across the redirect, attaches
`Authorization: Bearer` to direct API calls at the configured `apiBaseUrl`,
and logs out through the provider `end_session_endpoint` using the configured
post-logout redirect. It does not use SWA `/.auth` login/logout routes,
SWA-linked `/api` proxying or platform identity headers. Without an `auth`
configuration it only supports local mocked/dev runtime behavior: sign-in fails
closed with a configuration message rather than falling back to platform auth.
Tokens are never logged or persisted outside the browser session store.

## Automated Entra External ID provisioning (owner-approved)

`tools/memwell-cli` configures External ID idempotently through Microsoft Graph
using Azure CLI tenant tokens (no stored client secrets). A fresh environment
is fully provisioned in one explicitly authorized invocation:

```sh
# Fresh environment: bootstrap/reuse persistent identity, provision
# infrastructure, discover SWA/API outputs, reconcile identity/CORS/runtime
# configuration before publish, publish, then validate — all in one run.
az login --tenant '<external-tenant-id>'
./tools/shims/memwell provision all --action create \
  --bootstrap-identity --admin-consent --reconcile-identity --yes

# Subsequent provisioning after disposable dev teardown (identity outputs and
# post-teardown resources survive in the persistent tenant/outputs state):
./tools/shims/memwell provision all --action create \
  --reconcile-identity --yes
```

`--bootstrap-identity`, `--admin-consent` and `--reconcile-identity` are explicit
operation authorizations and are never inferred from `--yes`, `--ci` or
non-interactive mode. Existing tenant and approved credentials remain
prerequisites; no tenant or billing resource is created automatically. Routine,
partial, `--bicep-only`, `--dry-run` and `--action what-if` runs never perform
identity Graph mutations.

Standalone identity maintenance commands remain available:

```sh
# Review the plan read-only (uses operation-specific read permissions).
./tools/shims/memwell identity bootstrap --dry-run

# Apply privileged identity changes explicitly (existing API/SPA IDs reused;
# missing configured IDs fail closed).
./tools/shims/memwell identity bootstrap --authorize --admin-consent \
  [--web-origin https://<swa-host>]

# Reconcile tracked SPA redirect/logout URLs explicitly (least privilege).
./tools/shims/memwell identity reconcile --authorize \
  [--web-origin https://<swa-host>]

# Explicit operator-certificate recovery/rotation (preserves unrelated creds).
./tools/shims/memwell identity bootstrap --authorize --admin-consent \
  --rotate-operator-certificate

# Read-only local state inspection (no Azure/Graph calls):
./tools/shims/memwell identity status [--json]
```

`identity bootstrap` performs these idempotent operations:

1. Validates the Graph token tenant/audience against the configured
   `ENTRA_TENANT_ID` before any mutation, validates environment/subscription/
   base-name provenance in outputs, rejects tenant/client-ID conflicts with
   recorded state (including cross-environment reuse), and rejects API/SPA ID
   equality before writes.
2. Discovers OIDC metadata (`issuer`, `jwks_uri`, discovery URL) from the
   external tenant using `ENTRA_EXTERNAL_ID_ISSUER`, `ENTRA_TENANT_DOMAIN`, or
   the tenant's initial verified domain. The metadata issuer must belong to the
   configured tenant and match any explicit issuer override.
3. Binds every created/updated API, SPA and operator application with
   ownership tags for subscription, base name, environment and role. Untagged
   display-name matches, ambiguous/unrelated apps, mismatched recorded object IDs
   or service-principal IDs, and cross-environment reuse fail closed before
   writes. Deliberate adoption of the owner's existing API registration is
   allowed only when its explicit ID verifies via `api://<client-id>`/expected
   display name; the app is then tagged for safe idempotent retry. A legacy
   untagged environment-scoped `memorywell-<env>-spa` app is adopted only when
   it verifies as the MemoryWell SPA bound to the intended API registration
   (exact environment-scoped name/single-tenant audience and API scope
   `requiredResourceAccess`), then tagged; a legacy untagged
   `memorywell-<env>-operator` app is adopted only when verified by recorded
   operator ID, matching local/registered MemoryWell certificate credential,
   or its MemoryWell Graph role-access shape, then tagged; untagged/unrelated
   apps otherwise fail closed. Partial failures create no duplicates on rerun.
4. Reuses the configured API registration (or a uniquely named tagged
   `memorywell-<env>-api` registration), ensures the `api://<client-id>`
   identifier URI, v2 access tokens (`requestedAccessTokenVersion=2`) and the
   delegated scopes `access_as_user`, `memory.read`, `memory.write`,
   `media.read`, `media.write`, `transcript.write` with deterministic scope IDs.
5. Ensures the API and SPA service principals and creates/reuses the public
   `memorywell-<env>-spa` registration with authorization-code + SPA redirect
   URIs and implicit grant disabled (PKCE S256 is used by the SPA; no client
   secret). The SPA `requiredResourceAccess` is limited to `access_as_user`.
6. Creates or reconciles the `AllPrincipals` administrator consent grant for
   the SPA to the API with scope `access_as_user` only, then verifies the grant
   with bounded propagation retries and fails closed if it is missing/drifted.
7. Verifies the tenant's built-in `EmailOTP` identity provider (SMS and premium
   methods are never configured) and creates/reuses the environment user flow
   `memorywell-<base>-<env>-email-otp` bound to the SPA application. The flow
   is verified for application binding, email-OTP-only provider, sign-up,
   attribute and page configuration; drift is repaired with supported Graph
   v1.0 attribute add/remove `$ref` calls and targeted settings/page PATCH
   operations rather than a blanket attributes PATCH. Unrelated flows (wrong
   app binding) are rejected, recorded IDs are preserved, and partial Graph
   failures report applied-write counts accurately for safe idempotent rerun.
8. Saves non-secret identity settings into the provenance-checked environment
   outputs (`identity.tenantId`, `apiClientId`, `spaClientId`, `issuer`,
   `discoveryUrl`, `jwksUri`, `userFlowId`, `managedRedirectUris`, ...).
   `memwell provision` and `memwell publish web` consume these as fallbacks, so
   application configuration is populated automatically. Verified BFF output
   `bff.functionAppFqdn` is required (hostnames are never guessed from names);
   the CLI derives `mcpResourceUrl` from it and updates the BFF runtime setting
   before publishing. `mcpAuthorizationServers` defaults to the discovered
   issuer.

`identity bootstrap` and `identity reconcile` select `SUBSCRIPTION_ID` from
`.env` with `az account set --subscription` before Graph calls; `--dry-run` and
`identity status` remain read-only and leave the active subscription unchanged.
Signing in to the target External ID tenant with
`az login --tenant <external-tenant-id>` is still required for Graph tokens.

When the Azure CLI token lacks the required delegated Graph permissions but has
`Application.ReadWrite.All` and `AppRoleAssignment.ReadWrite.All`, an authorized
`identity bootstrap` automatically creates/reuses a tagged dedicated
`memorywell-<env>-operator` app registration with the required Graph
application permissions, validates/generates a certificate stored beside the
environment outputs (`identity-operator.pem`, mode `0600`, atomic write), and
authenticates with an app-only client-assertion token. Operator client/app
state is saved in
`identity.operatorClientId`/`operatorAppObjectId`/`operatorServicePrincipalId`
and reused idempotently; a pre-created operator app can also be supplied via
`ENTRA_OPERATOR_CLIENT_ID` + `ENTRA_OPERATOR_CERTIFICATE`.

Operator credential safety:

- Unrelated existing `keyCredentials` are always preserved. Bootstrap appends
  or reuses only its own MemoryWell-managed credential and never silently
  rotates/overwrites owner credentials.
- Certificate/key match, validity/expiry, registered credential identity and
  owner-only file permissions are validated; insecure, malformed, expired or
  missing managed credentials fail closed with recovery guidance.
- Explicit `--rotate-operator-certificate` (or provision
  `--rotate-operator-certificate` with `--bootstrap-identity`) requires an
  authorized principal and replaces only MemoryWell-managed credentials while
  preserving unrelated owner credentials, reporting key identities/expiry and
  cleanup/revocation guidance without leaking secrets.
- Newly minted operator tokens have required permissions and tenant/audience
  validated with bounded propagation retries before use.

`identity reconcile` updates only the SPA redirect/logout URLs and
`mcpResourceUrl` output: it adds the current deployed HTTPS SWA origin, removes
only previously tracked obsolete MemoryWell-managed URLs, and preserves
unrelated `.azurestaticapps.net` as well as owner-managed custom
redirect/logout URLs (the URL suffix alone never proves ownership). Provision
runs reconcile this before publishing; exact backend CORS and dependent runtime
settings are reconciled from verified outputs in the same pre-publish phase.
`identity reconcile` requires only `Application.ReadWrite.All` (or
`Application.Read.All` for dry-run), is idempotent, and does not create
applications, scopes, grants or user flows. Dry-run mode performs read-only
inspection and never writes Graph or local outputs.

### Required permissions and least privilege

Use an identity in the target External ID tenant with only the delegated Graph
permissions and Entra roles needed for the requested operation (no client
secret is stored by the CLI; prefer `az login --tenant <tenant-id>` with MFA or
a federated/certificate service principal through Azure CLI):

Permission requirements are validated for the actual operation (including configured and newly minted operator tokens); `--dry-run` uses read-only permissions and never creates keys/apps. `status` performs no Azure/Graph calls.

| Operation                                                    | Delegated Microsoft Graph permissions                                                                                                                                                                                                                             | Entra role(s)                                                                                                                                                             |
| ------------------------------------------------------------ | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Read-only bootstrap dry-run (`identity bootstrap --dry-run`) | `Application.Read.All`, `DelegatedPermissionGrant.Read.All`, `EventListener.Read.All`, `IdentityProvider.Read.All`; `Organization.Read.All` unless `ENTRA_TENANT_DOMAIN`/issuer is supplied (ReadWrite grants satisfy matching Read grants)                       | Application Reader / External ID User Flow Administrator read scope                                                                                                       |
| `identity bootstrap`                                         | `Application.ReadWrite.All`, `DelegatedPermissionGrant.ReadWrite.All`, `AppRoleAssignment.ReadWrite.All` (operator app fallback), `EventListener.ReadWrite.All`, `IdentityProvider.Read.All`; `Organization.Read.All` only when deriving the domain automatically | Application Administrator or Cloud Application Administrator; External ID User Flow Administrator; consent requires an administrator allowed to grant tenant-wide consent |
| `identity reconcile` (write)                                 | `Application.ReadWrite.All`                                                                                                                                                                                                                                       | Application Administrator or Cloud Application Administrator (or ownership of the SPA registration)                                                                       |
| `identity reconcile --dry-run`                               | `Application.Read.All` (satisfied by `Application.ReadWrite.All`)                                                                                                                                                                                                 | Application Reader / Application Administrator read access                                                                                                                |

No `*` wildcard permissions, no SMS/premium authentication, no paid M2M flow
and no client secrets are required. Permission or configuration failures fail
closed before state is saved; permission errors identify the missing delegated
permissions and tenant login action. `--admin-consent` is required in addition
to `--authorize` before any administrator consent grant is created or changed.

### Lifecycle, environments and teardown safety

- Configure a separate External ID tenant and Azure subscription per
  environment (`dev`, `staging`, `prod`) through that environment's `.env`/CI
  variables; no tenant or client IDs are hardcoded or committed. Keep the
  `Microsoft.AzureActiveDirectory/ciamDirectories` (or legacy
  `b2cDirectories`/`guestUsages`) tenant/billing resource outside the
  disposable `rg-<base>-<env>` resource group.
- The external tenant, API/SPA app registrations, service principals,
  administrator consent, billing association, user identities and user flows
  are persistent and survive daily `rg-memwell-dev` teardown. Teardown never
  calls Microsoft Graph; before any deletion or vault purge it inventories
  every selected resource group—including `--shared` and `--dry-run`—and fails
  closed (non-zero, zero mutations) on inventory errors or any
  `Microsoft.AzureActiveDirectory/*` identity/billing resource. Local
  provenance-checked identity outputs and operator credentials are not removed
  by teardown. Reprovision after teardown reuses stable tenant/API/SPA/operator
  and user-flow IDs and reconciles new authoritative origins in one invocation.
- Re-running bootstrap is idempotent and preserves application client IDs and
  user-flow IDs; duplicate display names, configured missing app IDs or
  conflicting saved IDs fail closed rather than creating replacements.
- Contributors consent in the web UI by choosing a chronicle, a configured
  verified integration client (or the verified browser client when no extra
  client is configured) and least-privilege scopes. Grants are stored in
  `integrationGrants`, listed and revoked through `/api/v1/grants`; external
  clients cannot create/revoke grants and receive only `memory.read`,
  `memory.write`, `media.read`, `media.write` or `transcript.write` over the
  granted chronicle. No delete/admin scope exists. External MCP/AI clients are
  owner-registered separately and added to `INTEGRATION_ALLOWED_CLIENT_IDS`;
  the CLI does not create paid M2M clients or widen SPA consent to contributor
  scopes.
- Revocation/expiry takes effect on the next request; live membership and
  privacy visibility are re-checked each time.

### Initial owner/admin setup and existing resources

1. Owner creates/confirms one External ID external tenant per environment and
   links it to the intended Azure subscription (billing association). Existing
   tenant resources are reused; do not create a replacement if a configured
   `ENTRA_TENANT_ID`/`ENTRA_API_CLIENT_ID` already exists. Verify existing
   registrations read-only before first mutation.
2. Set non-secret `ENTRA_TENANT_ID`, optional `ENTRA_TENANT_DOMAIN`/
   `ENTRA_EXTERNAL_ID_ISSUER`, existing `ENTRA_API_CLIENT_ID`/
   `ENTRA_SPA_CLIENT_ID` (when reusing) and `INTEGRATION_ALLOWED_CLIENT_IDS`
   for external MCP clients; keep `ENABLE_DEV_SYNTHETIC_USERS=false` for real
   External ID dev acceptance.
3. Sign in to the target tenant with the least-privilege permissions above.
   For a fresh environment, review read-only (`identity bootstrap --dry-run` or
   `provision all --dry-run` with configured identity) and then run the
   single-invocation authorized command
   `./tools/shims/memwell provision all --action create --bootstrap-identity --admin-consent --reconcile-identity --yes`.
4. After disposable dev teardown, run
   `./tools/shims/memwell provision all --action create --reconcile-identity --yes`
   to reprovision in one invocation with stable persistent identity IDs and new
   authoritative SWA/API origins. Provisioning/publish consume refreshed
   `identity.*` outputs automatically, reconcile redirects/CORS/runtime settings
   before publish, and invalidate functions fingerprints when settings change.
   Create provisioning without bootstrap still validates web identity
   prerequisites before mutating Azure and fails fast with guidance; partial
   (`--only foundation|databases`) or `--bicep-only` runs are unaffected.
5. Confirm live browser login/logout with a synthetic account, API bearer token
   validation and household isolation only after explicit owner approval.
   Live tenant creation/configuration, administrator consent and identity
   migration remain owner-gated; existing dev data mappings must be exported
   and reconciled against verified `(iss, sub)` pairs; never match by email or
   display name.

The staging lifecycle workflow passes non-secret Entra/MCP/SPA client IDs from
GitHub environment variables; values are not committed. CI tests use mocked
Graph/discovery responses and never require tenant credentials.
