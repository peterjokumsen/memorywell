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

## Tenant and consent setup (owner-approved)

1. Provision a separate External ID tenant per environment boundary (dev,
   staging/production) using supported identity tooling; do not reuse the
   workforce tenant or paid M2M/premium add-ons.
2. Register a public SPA client (authorization code + PKCE, exact redirect/logout
   URI `https://<web-host>/`; no client secret) and an API app registration
   exposing delegated contributor scopes plus `access_as_user` for the browser.
3. Configure API audience/authority/environment app settings
   (`ENTRA_EXTERNAL_ID_ISSUER`, `ENTRA_API_CLIENT_ID`, optional
   `ENTRA_TENANT_ID`/`ENTRA_JWKS_URI`/`ENTRA_DISCOVERY_URL`), SPA client
   (`ENTRA_SPA_CLIENT_ID`), `INTEGRATION_ALLOWED_CLIENT_IDS` for every external
   MCP/AI client, `MCP_RESOURCE_URL`/optional `MCP_AUTHORIZATION_SERVERS`,
   `CORS_ALLOWED_ORIGINS=https://<web-host>` and the optional explicit publish
   overrides; keep environment identifiers isolated. The publish step generates
   the browser runtime config and fails closed when config is missing or invalid.
   Provisioning/CLI passes these settings into the BFF app settings and
   invalidates its config fingerprint when they change.
4. Contributors consent in the web UI by choosing a chronicle, a configured
   verified integration client (or the verified browser client when no extra
   client is configured) and least-privilege scopes. Grants are stored in
   `integrationGrants`, listed and revoked through `/api/v1/grants`; external
   clients cannot create/revoke grants and receive only `memory.read`,
   `memory.write`, `media.read`, `media.write` or `transcript.write` over the
   granted chronicle. No delete/admin scope exists.
5. Revocation/expiry takes effect on the next request; live membership and
   privacy visibility are re-checked each time.

The staging lifecycle workflow passes non-secret Entra/MCP/SPA client IDs from
GitHub environment variables; values are not committed. Live tenant
creation/configuration, identity migration and consent verification require
explicit owner approval. Existing dev data mappings must be exported
and reconciled against verified `(iss, sub)` pairs; never match by email or
display name.
