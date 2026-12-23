# Data durability and restore runbook (#88)

MemoryWell stores irreplaceable family memories, relationships and media.
Cost optimization must never remove backups, shorten retention without owner
approval, or perform a destructive migration before verified recovery.

## RPO / RTO targets

These are operational targets to validate during the isolated restore drill
(record measured values in the evidence table). They are not a substitute for a
successful restore.

| Data                                                                                                                               | Protection                                                                          | RPO target                                                       | RTO target                              | Retention                                                             |
| ---------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------- | ---------------------------------------------------------------- | --------------------------------------- | --------------------------------------------------------------------- |
| Cosmos DB (canonical memories, households, chronicles, contributors, invites, prompts, transcripts, flags, alias history, digests) | Continuous backup (7-day tier default; 30-day optional) or periodic backup >= 168 h | <= 15 min (verify continuous restore point)                      | <= 4 h to isolated account + app switch | 7 days default; 30 days if owner selects/approves cost                |
| PostgreSQL mirror (`documents` vector mirror while PostgreSQL remains)                                                             | Flexible Server automated backups/PITR                                              | <= 15 min (PITR granularity dependent)                           | <= 2 h isolated server                  | 7 days default (7–35 configurable), retain while PostgreSQL is in use |
| Blob originals (`photos`, `voice-notes`) and derivatives/transcripts                                                               | Versioning + blob/container soft delete (#245)                                      | <= 24 h for accidental deletion; backup/restore for account loss | <= 4 h                                  | Soft delete 30 days; lifecycle never expires originals                |
| Key Vault configuration/secrets                                                                                                    | Soft delete + purge protection (prod)                                               | Configuration re-applied from recovery procedure                 | <= 1 h                                  | Soft delete retention/subscription policy                             |
| Storage/Function deployment packages and Event Grid DLQ                                                                            | Source-controlled/reproducible; DLQ operational                                     | Redeploy from Git; DLQ replay per EVENTS.md                      | Rebuild time                            | Operational; no automatic expiry of canonical data                    |

Targets are intentionally conservative and remain subject to the measured
drill; if a target cannot be met, document the gap and owner decision.

## Backup tiers and estimated ongoing costs

Verify current Azure regional pricing before recording spend; do not fabricate
observed costs. Expected cost drivers:

- **Cosmos continuous backup:** included protection feature; verify any
  backup-storage/overage charge for the account mode and retained volume. The
  default 7-day continuous tier is the cost-conscious default; 30-day tier
  requires a documented owner decision and #239 cost check.
- **PostgreSQL flexible server:** first backup retention window may be included
  or charged as extra backup storage beyond server storage; confirm with the
  monthly bill. Keep retention >= 7 days; if PostgreSQL is retired after #238
  parity and owner approval, replace with Cosmos continuous backup evidence.
- **Blob versioning/soft delete:** retained old versions and soft-deleted blobs
  bill as stored bytes; monitor bytes and keep soft-delete retention aligned to
  the recovery target without deleting required backups.
- **Key Vault:** soft delete/purge protection is part of standard vault;
  no cost saving justifies disabling purge protection in prod.
- **Logs/audit:** keep required failure/DLQ/restore evidence; do not expire
  required audit/backup records to hit a budget.

## Read-only verification

Run:

```bash
./tools/shims/memwell backup verify
```

The command only reads Azure settings and reports skip/failure clearly when a
resource is not provisioned yet:

- Cosmos `backupPolicy` must be **Continuous** with `Continuous7Days` or
  `Continuous30Days`, or **Periodic** with retention >= 168 hours.
- Key Vault soft delete must be enabled; prod requires purge protection enabled.
- PostgreSQL `backupRetentionDays` must be >= 7.
- Storage account blob service must have versioning enabled and blob/container
  soft delete enabled (from #245; if absent, verify and deploy the storage
  update before relying on the drill).
- Missing resources are reported as skipped, not silently passed; malformed or
  unsafe settings fail the command.

## TTL policy

TTL is allowed **only** for explicitly classified transient data. Never set TTL
on canonical family memories, original media, aliases/history, flags/audit
records or required backups/configuration. Current templates do not configure a
Cosmos TTL on canonical containers; `temporary-uploads` expiry (#245) applies
only to staging blobs and remains recoverable via soft delete/versioning. Any
new TTL requires classification, tests and owner approval.

## Isolated restore drill (safe fixtures)

Perform in a non-production isolated resource group/account; never point the
drill at live family data. Use only synthetic fixtures (`memwell seed` /
test data) and record evidence.

1. **Capture source state:** record resource IDs, deployment outputs, Cosmos
   database/container names and partition keys, configured backup policy/tier,
   optional Postgres retention (skipped when `ENABLE_POSTGRES=false`), storage
   versioning/soft-delete, and current `memwell seed` / `memwell verify-seed`
   counts/hashes (seed commands require `ENABLE_POSTGRES=true`).
2. **Cosmos restore:** restore a continuous backup point (or periodic backup
   export/import) into a new isolated account/database following Azure's
   restore procedure for the account mode. Verify `disableLocalAuth` and
   assign the isolated identity Cosmos Data Contributor on the restored
   database. Confirm all 11 containers and the `memories` quantizedFlat vector
   policy/1536 dimensions exist.
3. **PostgreSQL restore:** point-in-time restore to a new isolated flexible
   server; install `vector` extension and compare `documents` rows/metadata
   against Cosmos. If PostgreSQL has been retired (#238), document the verified
   export/recovery replacement and skip only with owner approval.
4. **Blob restore/versioning test:** in isolated storage, upload synthetic
   fixture to `photos`/`voice-notes`/`media-derived`, overwrite/delete it,
   verify version/soft-delete restore returns the original hash/size, and verify
   derivatives can be regenerated. Confirm lifecycle policy never selects
   `photos/` or `voice-notes/`.
5. **Reconcile canonical data:** run the reconciliation checklist below against
   the restored environment; run `./tools/shims/memwell verify-seed` and record
   any differences. Do not declare success if counts/IDs/relationships differ
   without an approved reconciliation plan.
6. **Access and embeddings:** verify household/chronicle/contributor isolation
   and auth on restored data; verify embeddings are present or rebuild missing
   embeddings through the idempotent processing path; verify repeated
   processing/retries do not create duplicate memories/flags.
7. **Record evidence and rollback:** attach the completed evidence table,
   restore timestamps/IDs, observed RPO/RTO, failures and owner approval. Keep
   the original resources untouched until verification and an approved rollback
   plan exist. Deletion of original backups/accounts requires explicit owner
   approval and #240 classification checks (never in an automated drill).

### Reconciliation checklist

- [ ] Household, chronicle and contributor counts/IDs match; aliases and alias
      history relationships match; cadence/roles/permissions preserved.
- [ ] Canonical `memories` counts/IDs match, both `body` and `text`/`authorAlias`
      fields intact, embeddings dimension/presence verified (rebuild plan for
      missing vectors).
- [ ] Invites, prompts, transcripts, flags, digests and change-feed lease
      state accounted for; no TTL accidentally removed required data.
- [ ] `documents` Postgres mirror matches stable UUID v5 IDs/metadata while
      PostgreSQL is present; export/reconcile if retiring it.
- [ ] Photo/voice originals match names/hashes/sizes; derivatives regenerable;
      authenticated retrieval and export work; cross-household access denied.
- [ ] Backup settings/access verified on restored resources; logs/telemetry
      show restore and failed-job visibility.

## Evidence template

```markdown
| Field                                                 | Evidence |
| ----------------------------------------------------- | -------- |
| Drill date / operator / owner approval                |          |
| Isolated resource IDs                                 |          |
| Source restore point/timestamp                        |          |
| Restore start/end (measured RTO)                      |          |
| Measured RPO / data gap                               |          |
| Cosmos policy/tier + restored containers/vector index |          |
| PostgreSQL retention/PITR + mirror reconciliation     |          |
| Storage versioning/soft-delete restore hash check     |          |
| Canonical counts/IDs/aliases/access checks            |          |
| Embedding rebuild/replay results                      |          |
| Issues found / follow-up issue                        |          |
| Rollback preserved until (date/owner)                 |          |
```

## Guardrails and approvals

- Verified recovery, explicit owner approval and a rollback plan are required
  before destructive migration, retirement or lifecycle changes affecting
  persistent family data.
- No backup removal purely to hit a cost target; budgets/alerts are not caps.
- Coordinate with #240 (teardown protection), #238/#242 (database mode
  migration), #245 (media lifecycle) and #239 (measured spend comparison).
