# CI scheduled teardown

`./tools/shims/memwell teardown` is meant to run between study sessions. This workflow runs
it for you: **nightly at 02:00 UTC** it deletes the disposal development
environment resource group (`rg-<base>-dev`) and purges the soft-deleted Key
Vault so the next `provision env` can recreate it under the same name.

Teardown is **fail-closed and classification-gated**:

- The environment must be in `TEARDOWN_ALLOWED_ENVIRONMENTS` (default `dev`;
  only `dev*` entries and an explicit `staging` entry are valid). Production,
  legacy `test` and unknown selectors are rejected before any Azure mutation or
  Key Vault purge.
- The resource group and its resources must all carry
  `Environment=<env>`, `BaseName=<base>` and the profile's classification:
  dev `Lifecycle=disposable` / `DataClass=synthetic`; staging
  `Lifecycle=protected` / `DataClass=synthetic`; prod/persistent
  `Lifecycle=persistent` / `DataClass=family`. Missing, mixed or conflicting
  tags abort teardown without deleting anything. Provisioning applies these
  tags centrally; legacy `test` resources remain persistent/family and are
  never auto-reclassified. For legacy Container Apps resources created before
  `Lifecycle`/`DataClass` tags were added, matching `Environment`/`BaseName`
  tags on `Microsoft.App/managedEnvironments` and
  `Microsoft.App/containerApps` are accepted only in dev when no conflicting
  classification tags are present; other partially tagged or tagless resources
  still fail closed.
- Staging deletion additionally requires manual dispatch, the explicit
  `staging` entry in `TEARDOWN_ALLOWED_ENVIRONMENTS`, a protected/scoped
  operator identity limited to staging resources, and review of the dry-run
  inventory. Scheduled nightly runs only ever target dev.
- Destructive runs require `--yes` (the workflow passes it after the dry-run
  review); non-interactive runs without `--yes` fail closed. Manual interactive
  runs prompt for confirmation.
- `--shared` deletes the shared resource group and implies
  `--allow-shared-delete` (the explicit flag remains accepted for
  compatibility). Scheduled runs never delete the shared resource group; manual
  `delete_shared: true` remains an explicit workflow override.

The shared resource group (`rg-<base>-shared`, holding shared dependencies) is
**kept** by default — see [Shared RG lock](#shared-rg-lock).

### Persistent Entra External ID resources

The External ID external tenant, API/SPA app registrations, service principals,
administrator consent grant, billing association, user identities and email-OTP
user flow are persistent ownership resources, not disposable dev infrastructure.
They live outside `rg-<base>-<env>` (keep any
`Microsoft.AzureActiveDirectory/ciamDirectories`, legacy `b2cDirectories` or
`guestUsages` tenant/billing resource outside the disposable environment
resource group) and are never deleted by nightly teardown:

- Teardown never calls Microsoft Graph and does not delete local
  provenance-checked `.memwell/.../outputs.json` identity configuration.
- Teardown inventories **every selected resource group**—the environment RG and,
  when `--shared` is selected, the shared RG—before any deletion or Key Vault
  purge, including `--dry-run` and explicitly authorized shared deletion.
  Inventory command failure or malformed data fails closed with non-zero status
  and zero mutations. If either selected resource group contains any
  `Microsoft.AzureActiveDirectory/*` identity/billing resource, teardown
  refuses with an explicit persistent-identity refusal even when resources are
  tagged disposable or shared deletion is authorized. Move/link the external
  tenant to a persistent resource group rather than bypassing this guard.
- Local provenance-checked identity outputs and operator certificate state
  survive teardown. Re-provisioning in one invocation
  (`memwell provision all --action create --reconcile-identity --yes`) reuses
  the stable tenant/API/SPA/operator/user-flow IDs and reconciles new SWA/API
  origins, redirect/logout URLs, exact CORS and runtime settings before
  publishing. See [AUTH_IDENTITY.md](AUTH_IDENTITY.md).

## Staging lifecycle (on demand)

`.github/workflows/staging-lifecycle.yml` is a manual, protected path for the
synthetic `staging` profile (#394). It never runs on a schedule and refuses any
selector other than `staging`; mutation requires `confirm_staging=true`.

- `dry-run-inventory` runs `./tools/shims/teardown --dry-run --purge-vault`
  with `ENVIRONMENT=staging` and `TEARDOWN_ALLOWED_ENVIRONMENTS=staging`.
- `provision` runs `./tools/shims/provision all --yes` (or add the `dry_run`
  input) with `ENABLE_DEV_SYNTHETIC_USERS=false` and profile-owned private
  networking. Staging refuses public Cosmos fallback and missing network
  outputs; identity bootstrap/reconciliation remain explicit flags and are not
  implied by `--yes`.
- `teardown` runs the dry-run inventory, then deletes only when the explicit
  `staging` allowlist, `Lifecycle=protected` / `DataClass=synthetic` tags and
  protected identity checks pass.

The workflow uses the protected `azure` GitHub environment and OIDC. Add a
`DEPLOYMENT_SP_OBJECT_ID` secret for the scoped staging deployment identity
(also used for scoped storage/Key Vault role assignments). PostgreSQL and its
staging password/private-endpoint variables were retired by #552. Restrict that
identity's Azure role assignments to `rg-<base>-staging` and its staging
storage/vault/key resources only; never grant it production delete permissions.
Optional variables: `STAGING_ENABLE_KEYVAULT_PRIVATE_ENDPOINT`,
`CORS_ALLOWED_ORIGINS`, `SWA_SKU` (default `Free`; `Standard` only for an
owner-approved recorded blocker), `ENTRA_EXTERNAL_ID_ISSUER`,
`ENTRA_API_CLIENT_ID`, `ENTRA_SPA_CLIENT_ID`, `ENTRA_TENANT_ID`,
`ENTRA_JWKS_URI`, `ENTRA_DISCOVERY_URL`, `MCP_RESOURCE_URL`,
`MCP_AUTHORIZATION_SERVERS`, `INTEGRATION_ALLOWED_SCOPES`,
`INTEGRATION_ALLOWED_CLIENT_IDS` and optional explicit
`MEMORYWELL_API_BASE_URL` / `MEMORYWELL_WEB_ORIGIN` HTTPS overrides used to
generate the deployed browser runtime config. Missing or invalid browser
OIDC/API config fails the web publish before deployment.

Setup is one-time and manual: Azure app registration + RBAC, then GitHub
environment/secrets/variables.

---

## 1. Azure: service principal and RBAC

The workflow authenticates with **OIDC workload identity federation** — there is
no client secret stored anywhere, and the identity can only be used by this
repository.

### 1.1 Create the app registration

```bash
APP_ID=$(az ad sp create-for-rbac \
  --name sp-memorywell-teardown \
  --query appId -o tsv)
TENANT_ID=$(az ad sp show --id "$APP_ID" --query tenantId -o tsv)
echo "client_id=$APP_ID"
echo "tenant_id=$TENANT_ID"
```

`create-for-rbac` does not create a password. Copy `client_id` and
`tenant_id` — both are needed below.

### 1.2 Role assignments

Prefer the narrowest scope that still works. The teardown identity does **not**
need access to production or persistent resources:

1. If the disposable dev resource group already exists, grant **Contributor**
   only on that group (`/subscriptions/<sub>/resourceGroups/rg-<base>-dev`). The
   CLI's tag/allowlist checks remain the second line of defence.
2. If `rg-<base>-dev` is recreated on every provisioning run, scope a dedicated
   teardown identity to a non-production subscription or use a custom role that
   denies `Microsoft.Resources/subscription*`/production group scopes. Never
   assign delete permissions to the production resource group.
3. Grant **Key Vault Contributor** only on the disposable vault/deleted-vault
   scope where your tenant allows it; grant **Owner** only when the tenant
   requires it for purge (see below).

```bash
SUBSCRIPTION_ID=<your subscription id>

# Use the service principal's **object id**, not the app (client) id. For this
# app they differ (appId 2c8826d7-…, objectId 281d183d-…), so assigning to
# $APP_ID succeeds but silently binds to nothing.
SP_OBJECT_ID=$(az ad sp show --id "$APP_ID" --query id -o tsv)
echo "$SP_OBJECT_ID"

# Preferred: scope to the disposable dev RG and its vault, not the whole
# subscription. Recreate this assignment after `provision env` if needed.
DEV_RG="/subscriptions/$SUBSCRIPTION_ID/resourceGroups/rg-memwell-dev"
az role assignment create \
  --assignee-object-id "$SP_OBJECT_ID" \
  --assignee-principal-type ServicePrincipal \
  --role "Contributor" \
  --scope "$DEV_RG"

az role assignment create \
  --assignee-object-id "$SP_OBJECT_ID" \
  --assignee-principal-type ServicePrincipal \
  --role "Key Vault Contributor" \
  --scope "$DEV_RG"
```

| Role                  | Needed for                                               |
| --------------------- | -------------------------------------------------------- |
| Contributor           | `az group delete` on the allowlisted disposable dev RG   |
| Key Vault Contributor | `az keyvault purge` on the disposable soft-deleted vault |

If your subscription requires subscription-wide assignment for rotation or
`--shared` maintenance, use a separate manual/owner-approved identity rather
than the scheduled identity, and keep production RGs out of its scope.

Verify (RBAC propagation can take up to ~5 minutes). Check `principalId` in the
output — it must equal `$SP_OBJECT_ID`. Filtering by `--assignee` returns an empty
list here even when the assignments exist, so scope-and-filter instead:

```bash
az role assignment list --scope "/subscriptions/$SUBSCRIPTION_ID" \
  --query "[?principalId=='$SP_OBJECT_ID'].{role:roleDefinitionName, scope:scope}" -o table
```

If `az keyvault purge` is refused with an authorization error, add **Owner** at
the same subscription scope — purge of a soft-deleted vault is evaluated against
the deleted resource, and some subscriptions block it for Contributor.

### 1.3 Federated credential

```bash
# Get the exact subject GitHub will present — do not hand-write it.
OWNER_ID=$(gh api repos/<your-github-user>/memorywell --jq .owner.id)
REPO_ID=$(gh api repos/<your-github-user>/memorywell --jq .id)

# with cred.json:
{
  "name": "memorywell-teardown-env-azure",
  "issuer": "https://token.actions.githubusercontent.com",
  "subject": "repo:<your-github-user>@$OWNER_ID/memorywell@$REPO_ID:environment:azure",
  "audiences": ["api://AzureADTokenExchange"]
}

az ad app federated-credential create \
  --parameters cred.json \
  --id "$APP_ID"
```

The `subject` **must** match the GitHub environment name in
[step 2](#2-github-environment-secrets-and-variables) character for character —
and the `environment:azure` segment means the subject only works if the
`azure` environment exists and is attached to the job.

GitHub includes the **numeric owner and repo ids** in the subject
(`repo:owner@12345/repo@67890:environment:azure`). The older id-less form
(`repo:owner/repo:environment:azure`) is not what is presented any more, and
login fails with:

```
AADSTS700213: No matching federated identity record found for presented
assertion subject 'repo:...'
```

Get the ids with `gh api repos/<owner>/<repo> --jq .id` (and `.owner.id`) as
above. If an id-less credential already exists it can be deleted:

```bash
az ad app federated-credential delete --id "$APP_ID" \
  --parameters memorywell-teardown-main
```

---

## 2. GitHub: environment, secrets and variables

Repo → **Settings** → **Environments** → **New environment**, named `azure`.
Add a **secret**:

| Name                    | Value                                  |
| ----------------------- | -------------------------------------- |
| `AZURE_SUBSCRIPTION_ID` | Subscription containing `rg-memwell-*` |
| `AZURE_CLIENT_ID`       | app id from 1.1                        |
| `AZURE_TENANT_ID`       | tenant id from 1.1                     |

All three must be **secrets**, not variables — the workflow reads them via
`${{ secrets.* }}`. Stored as variables the OIDC login step gets empty values
and fails with `Not all values are present. Ensure 'client-id' and 'tenant-id'
are supplied`.

Repository-level secrets work too (an environment secret shadows a repository
one, and `${{ secrets.* }}` falls back to repository scope), so
`AZURE_CLIENT_ID` / `AZURE_TENANT_ID` may live under **Settings → Secrets and
variables → Actions → Secrets** instead. `AZURE_SUBSCRIPTION_ID` is the one to
keep on the `azure` environment, since it is subscription-specific.

```bash
# sanity check that all three resolve, after saving them
gh secret list
gh secret list --env azure
```

Add **variables** (Settings → Secrets and variables → Actions → Variables tab):

| Name          | Value        | Notes                    |
| ------------- | ------------ | ------------------------ |
| `BASE_NAME`   | `memwell`    | must match your `.env`   |
| `LOCATION`    | `westeurope` | must match your `.env`   |
| `SHARED_LOCK` | `true`       | see below                |
| `ENVIRONMENT` | `dev`        | fallback for manual runs |

### Shared RG lock

`SHARED_LOCK` controls what happens to `rg-<base>-shared` (shared budget and any legacy shared resources such as an existing ACR):

| `delete_shared` input | Scheduled nightly run | Manual run                                                |
| --------------------- | --------------------- | --------------------------------------------------------- |
| not set / `false`     | kept                  | kept                                                      |
| `true`                | kept (ignored)        | deleted with `--shared` (implies `--allow-shared-delete`) |

The shared resource group is persistent and is **never** deleted by the
nightly schedule. A manual run must set `delete_shared: true`, which sets
`TEARDOWN_ALLOW_SHARED_DELETE=true` for that step only. Set
`SHARED_LOCK` is retained for backward compatibility but no longer enables
scheduled shared deletion. If the shared RG is deliberately deleted, recreate
it with `./tools/shims/provision shared` and confirm dependent environments
first.

Note that `az login`/RBAC aside, deletion of shared resources can make the next
deploy slower — recreate the shared group with
`./tools/shims/provision shared`.

---

## 3. First run

1. Trigger **Actions → scheduled-teardown → Run workflow** with `dry_run: true`.
   The log should print `rg-memwell-dev`, `kv-memwell-dev` and the shared
   decision, and touch nothing in Azure.
2. Run again with `dry_run: false`. Expect the RG delete, then a **Verify**
   step that polls `az group show` every 20 s for up to 30 min until the group
   is gone. Once up front and then every 10 min it also runs
   `check state --rg rg-memwell-dev` — the group's provisioning state and its
   resources' states — so a long drain shows _what_ it is waiting on rather
   than just "still exists". That report is informational: if it cannot be
   produced, the run logs a warning and the poll carries on.
3. **Read the run summary, not the log.** Both steps write to the run summary
   page: milestones as `##` headings, outcomes and problems as bullets, a state
   table per poll, and a closing table answering "is this environment gone and
   can I deploy again?". The vault wait sits inside a collapsible group in the
   log — expand it only when it fails.
4. The vault is settled in two places, because it only becomes visible as
   soft-deleted _after_ the group is gone: `teardown` waits up to 5 min for
   it and purges it, and **Verify** waits up to 5 more and purges it if it
   turned up in the meantime. A purge there is success, not failure — the next
   deploy needs the name free.
5. Confirm in the portal that `rg-memwell-dev` is gone and
   `rg-memwell-shared` still exists.
6. Confirm the next `./tools/shims/provision env` succeeds — that is the real proof the
   vault was purged (an un-purged vault blocks the same name).

## 4. Development and production lifecycles

- **Development (`dev*`):** synthetic fixtures only, disposable tags, nightly
  teardown allowed. No real family memories, media or production credentials
  belong here.
- **Production (`prod`) and shared:** `Lifecycle=persistent`; never selected by
  teardown, never purged or deleted by automation. Production Key Vault enables
  purge protection. Use a separate subscription/resource group boundary where
  possible so the disposable identity cannot reach production.
- **Recovery before destructive migration:** verified backups/restoration
  (#88) and owner approval are prerequisites before changing persistent data
  lifecycle or deleting superseded resources. Teardown never touches `prod`,
  shared dependencies, or any resource whose classification is missing or
  ambiguous; investigate the tag mismatch instead of bypassing the check.

## 5. Pausing / operating

- **Pause the nightlies:** GitHub → repo → Actions → `scheduled-teardown` →
  **Disable workflow**. Re-enable before your next study session.
- **Rebuild:** `./tools/shims/provision env` (plus `./tools/shims/provision shared` if the
  shared RG is gone).
- **Long inactivity:** GitHub disables scheduled workflows on repos with no
  activity for 60 days, so the nightly simply stops running. Check the Actions
  tab after a long break.
- **Rerun just the verification:** none needed — rerun the whole job; the RG
  delete is a no-op when the group is absent.

## 6. Troubleshooting

| Symptom                                              | Cause / fix                                                                                                                                            |
| ---------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `AADSTS70021: No matching federated identity record` | Federated-credential `subject` does not match `repo:<owner>@<owner-id>/<repo>@<repo-id>:environment:azure`                                             |
| `AuthorizationFailed` on `az group delete`           | Role assignment missing or not yet propagated (~5 min). Re-check with the verify command in 1.2                                                        |
| `Forbidden` on `az keyvault purge`                   | Add **Owner** at subscription scope (see 1.2)                                                                                                          |
| Verify step: `still soft-deleted`                    | Now auto-purged; a leftover usually means the purge was refused. Check the step output, then purge manually: `az keyvault purge --name kv-memwell-dev` |
| Job silently did nothing                             | Nightly schedule disabled (60-day inactivity) or workflow disabled in the Actions tab                                                                  |
| `set: LOCATION: parameter null` style script errors  | `tools/memwell-cli/internal/config` requires `BASE_NAME`/`LOCATION`/`SUBSCRIPTION_ID`; confirm the GitHub variables exist                              |

## 7. Related

- `./tools/shims/memwell teardown` — the script this workflow calls (flags: `--purge-vault`, `--shared`)
- `tools/memwell-cli/internal/config` — naming rules (`rg-<base>-<env>`, `kv-<base>-<env>`, `rg-<base>-shared`); these are the single source of truth for names passed into the Bicep deployment commands.
- `tools/memwell-cli/internal/log/` — the CLI logger (local and GitHub backends selected via `LOG_FORMAT`). Under Actions (`GITHUB_ACTIONS=true`) the GitHub backend is picked automatically and every level is written to the step's text log and, where applicable, to the workflow run summary (`$GITHUB_STEP_SUMMARY`). `step` becomes a `##` heading, `warn`/`error` are summary bullets _and_ annotations, `success` is a summary bullet, `info` stays log-only. The Verify step adds a per-poll state table and a closing outcome table to the same summary. Output goes to stderr, so nothing lands in the `$(...)` captures the commands rely on. Force one locally with `LOG_FORMAT=github ./tools/shims/teardown` to preview CI output (with `GITHUB_STEP_SUMMARY=/tmp/sum.md` to see the summary), or `LOG_FORMAT=local` to override the automatic pick.
- `tools/memwell-cli/internal/deploy` — shared `az` helpers (`subscription_name`, `group_exists`, `fetch_deployment_outputs`, vault probes)
- `./tools/shims/memwell check state --rg <name>` — single-group report used by the **Verify** step for progress: the group's provisioning state and its resources' states, no command traces, no log files. Exit code carries the verdict (0 gone, 1 not Succeeded, 2 all Succeeded, 64 usage error). Useful on its own after a partial deploy: `./tools/shims/check state --rg rg-memwell-dev`; add `--summary` to have it contribute a markdown table to the run summary
- `logs/<date>/<time>-<script>.log` — written by `InitCommandLog`: one combined per-run log with timestamped `[command]`, `[stdout]`, `[stderr]`, and section headers. Probes whose console output is hidden are still recorded, and command output captured by `$(...)` lands here rather than on the console. The run uploads them as the `script-logs-<env>` artifact (`if: always()`, 7-day retention), so a failed run stays diagnosable after the runner is gone
- `docs/HOSTING.md` — hosting and cost guardrails this workflow supports
