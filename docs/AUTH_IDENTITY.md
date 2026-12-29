# Identity, delegated auth and integration grants

MemoryWell target authentication uses a dedicated **Microsoft Entra External ID
external tenant** (ADR 0008). No tenant IDs, client IDs, secrets or certificates
are committed; configure each environment separately.

## Server configuration

Set these non-secret values through deployment app settings/environment:

| Variable                      | Purpose                                                                                               |
| ----------------------------- | ----------------------------------------------------------------------------------------------------- |
| `ENTRA_EXTERNAL_ID_ISSUER`    | Exact External ID v2 issuer, e.g. `https://<tenant>.ciamlogin.com/<tenant-id>/v2.0`                   |
| `ENTRA_API_CLIENT_ID`         | API audience (API app registration client ID / App ID URI audience)                                   |
| `ENTRA_TENANT_ID`             | Expected tenant ID (validated against `tid`)                                                          |
| `ENTRA_JWKS_URI`              | Optional explicit JWKS URI; otherwise discovered from `<issuer>/.well-known/openid-configuration`     |
| `ENTRA_DISCOVERY_URL`         | Optional explicit OIDC discovery URL                                                                  |
| `INTEGRATION_ALLOWED_SCOPES`  | Optional comma-separated subset of `memory.read,memory.write,media.read,media.write,transcript.write` |
| `CORS_ALLOWED_ORIGINS`        | Explicit browser origins allowed to call the API directly (never `*`)                                 |
| `DEV_SYNTHETIC_USERS_ENABLED` | Dev-only synthetic-header mode; rejected/ignored outside dev                                          |

Production endpoints verify `Authorization: Bearer <access token>` with PyJWT
and provider JWKS: RS256 signature, issuer, audience, tenant, expiry, `sub` and
delegated `scp`. ID tokens (no scope), app-only tokens (`idtyp=app` or
roles-only), wrong tenant/issuer/audience, expired tokens and spoofed
`x-ms-client-principal` headers are rejected. Verified identity is keyed by the
stable `(iss, sub)` pair stored as `(identityProvider, userId)`; Cosmos
membership remains authoritative on every request.

## Browser OIDC

Production static hosting injects `window.__MEMORYWELL_CONFIG__` (or a
`memorywell-config` meta tag JSON) with an `auth` object:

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
session, attaches `Authorization: Bearer` to API calls and handles redirect and
logout. Without an `auth` configuration (local synthetic dev/tests) it keeps
same-origin `/api/session` cookie behaviour. Tokens are never logged.

## Tenant and consent setup (owner-approved)

1. Provision a separate External ID tenant per environment boundary (dev,
   staging/production) using supported identity tooling; do not reuse the
   workforce tenant or paid M2M/premium add-ons.
2. Register a public SPA client (authorization code + PKCE, exact redirect/logout
   URIs) and an API app registration exposing delegated contributor scopes plus
   `access_as_user` for the browser.
3. Configure API audience/authority/environment app settings and the browser
   runtime config; keep environment identifiers isolated.
4. Contributors consent in the web UI by choosing a chronicle and least-privilege
   scopes. Grants are stored in `integrationGrants`, listed and revoked through
   `/api/v1/grants`; external clients cannot create/revoke grants and receive
   only `memory.read`, `memory.write`, `media.read`, `media.write` or
   `transcript.write` over the granted chronicle. No delete/admin scope exists.
5. Revocation/expiry takes effect on the next request; live membership and
   privacy visibility are re-checked each time.

Live tenant creation/configuration, identity migration and consent verification
require explicit owner approval. Existing dev data mappings must be exported
and reconciled against verified `(iss, sub)` pairs; never match by email or
display name.
