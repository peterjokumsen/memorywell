# Data durability and restore runbook (#88)

MemoryWell stores irreplaceable family memories, relationships and media.
Cost optimization must never remove backups, shorten retention without owner
approval, or perform a destructive migration before verified recovery.

## RPO / RTO targets

These are operational targets to validate during the isolated restore drill
(record measured values in the evidence table). They are not a substitute for a
successful restore.

| Data                                                                                                                                                                               | Protection                                                                          | RPO target                                                       | RTO target                              | Retention                                              |
| ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------- | ---------------------------------------------------------------- | --------------------------------------- | ------------------------------------------------------ |
| Cosmos DB (canonical memories, households, instance bootstrap, chronicles, contributors, invites, transcripts, flags, alias history, grants, audit/idempotency/rate-limit records) | Continuous backup (7-day tier default; 30-day optional) or periodic backup >= 168 h | <= 15 min (verify continuous restore point)                      | <= 4 h to isolated account + app switch | 7 days default; 30 days if owner selects/approves cost |
| Blob originals (`photos`, `voice-notes`), derivatives, temporary upload / deployment containers                                                                                    | Versioning + blob/container soft delete (#245)                                      | <= 24 h for accidental deletion; backup/restore for account loss | <= 4 h                                  | Soft delete 30 days; lifecycle never expires originals |
| Key Vault configuration/secrets                                                                                                                                                    | Soft delete + purge protection (prod)                                               | Configuration re-applied from recovery procedure                 | <= 1 h                                  | Soft delete retention/subscription policy              |
| Functions deployment package and source                                                                                                                                            | Source-controlled/reproducible                                                      | Redeploy from Git                                                | Rebuild time                            | Operational; no automatic expiry of canonical data     |

Targets are intentionally conservative and remain subject to the measured
drill; if a target cannot be met, document the gap and owner decision.

## Backup tiers and estimated ongoing costs

Verify current Azure regional pricing before recording spend; do not fabricate
observed costs. Expected cost drivers:

- **Cosmos continuous backup:** included protection feature; verify any
  backup-storage/overage charge for the account mode and retained volume. The
  default 7-day continuous tier is the cost-conscious default; 30-day tier
  requires a documented owner decision and #239 cost check.
- **Retired PostgreSQL mirror:** PostgreSQL is no longer part of the target
  topology (ADR 0008/#552). Existing live servers/data remain protected by their
  previous backup/retention settings until an owner-approved export, verify and
  cleanup plan completes; do not shorten retention or delete before verifying
  replacement recovery. Future restores rely on Cosmos backup/export and media
  storage as the canonical sources.
- **Blob versioning/soft delete:** retained old versions and soft-deleted blobs
  bill as stored bytes; monitor bytes and keep soft-delete retention aligned to
  the recovery target without deleting required backups.
- **Key Vault:** soft delete/purge protection is part of standard vault; no cost
  saving justifies disabling purge protection in prod.
- **Logs/audit:** keep required failure/restore evidence; do not expire required
  audit/backup records to hit a budget.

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
- Storage account blob service must have versioning enabled and blob/container
  soft delete enabled (from #245; if absent, verify and deploy the storage
  update before relying on the drill).
- Missing resources are reported as skipped, not silently passed; malformed or
  unsafe settings fail the command.

Legacy PostgreSQL backup validation is no longer part of `backup verify`.

## TTL policy

TTL is allowed **only** for explicitly classified transient data. Never set TTL
on canonical family memories, original media, aliases/history, flags/audit
records, grants, idempotency records or required backups/configuration. Current
templates do not configure a Cosmos TTL on canonical containers;
`temporary-uploads` expiry (#245) applies only to staging blobs and remains
recoverable via soft delete/versioning. Old live `consumerEvents`/`leases`
containers (if still present) are retired data and must be inventoried/exported
before any owner-approved cleanup. Any new TTL requires classification, tests
and owner approval.

## Isolated restore drill (safe fixtures)

Perform in a non-production isolated resource group/account; never point the
drill at live family data. Use only synthetic fixtures (`memwell seed` / test
data) and record evidence.

1. **Capture source state:** record resource IDs, deployment outputs, Cosmos
   database/container names and partition keys, configured backup policy/tier,
   any still-present legacy PostgreSQL/Workers/Event Grid resources with
   retention policy, storage versioning/soft-delete, and current
   `memwell seed` / `memwell verify-seed` counts/hashes.
2. **Cosmos restore:** restore a continuous backup point (or periodic backup
   export/import) into a new isolated account/database following Azure's
   restore procedure for the account mode. Verify `disableLocalAuth` and assign
   the isolated identity Cosmos Data Contributor on the restored database.
   Confirm the 13 target containers exist; legacy containers may also be
   restored from pre-cutover restore points and should be retained/exported
   rather than destructively rewritten during the drill.
3. **Legacy PostgreSQL data (only if present):** if a live legacy mirror/server
   still exists, document its export/verified retention replacement before
   owner-approved retirement. Do not make the new architecture depend on it.
4. **Blob restore/versioning test:** in isolated storage, upload synthetic
   fixture to `photos`/`voice-notes`/`media-derived`, overwrite/delete it,
   verify version/soft-delete restore returns the original hash/size, and verify
   derivatives can be regenerated. Confirm lifecycle policy never selects
   `photos/` or `voice-notes/`. Legacy queues/DLQ blobs are not required for the
   restored target app.
5. **Reconcile canonical data:** run the reconciliation checklist below against
   the restored environment; run `./tools/shims/memwell verify-seed` and record
   any differences. Do not declare success if counts/IDs/relationships differ
   without an approved reconciliation plan.
6. **Access and deterministic behavior:** verify household/chronicle/contributor
   isolation, token/grant authorization and private media retrieval on restored
   data; verify manual memory/alias/review writes succeed with no AI, queue or
   Event Grid dependency and repeated processing/retries do not create duplicate
   memories/flags/alias history entries.
7. **Record evidence and rollback:** attach the completed evidence table,
   restore timestamps/IDs, observed RPO/RTO, failures and owner approval. Keep
   the original resources untouched until verification and an approved rollback
   plan exist. Deletion of original backups/accounts/legacy resources requires
   explicit owner approval and #240 classification checks (never in an automated
   drill).

### Reconciliation checklist

- [ ] Household, chronicle and contributor counts/IDs match; aliases and alias
      history relationships match; roles/permissions preserved; cadence fields
      are ignored (not required) by target readers.
- [ ] Canonical `memories` counts/IDs match, both legacy (`body`,
      `aliasAtWriteTime`) and web (`text`, `authorAlias`) fields intact, media
      links and privacy flags preserved; legacy AI/embedding fields do not block
      reads or manual updates.
- [ ] Invites, transcripts, flags, grants, audit/idempotency/rate-limit records
      accounted for; no TTL accidentally removed required data.
- [ ] If a legacy PostgreSQL mirror is still present, export/reconcile its rows
      against restored Cosmos data and record owner-approved retirement status.
- [ ] Photo/voice originals match names/hashes/sizes; derivatives regenerable;
      authenticated retrieval and export work; cross-household access denied.
- [ ] Backup settings/access verified on restored resources; logs/telemetry
      show restore and failed-job visibility.

## Evidence template

```markdown
| Field                                                  | Evidence |
| ------------------------------------------------------ | -------- |
| Drill date / operator / owner approval                 |          |
| Isolated resource IDs                                  |          |
| Source restore point/timestamp                         |          |
| Restore start/end (measured RTO)                       |          |
| Measured RPO / data gap                                |          |
| Cosmos policy/tier + restored target/legacy containers |          |
| Legacy PostgreSQL/queue inventory and retirement state |          |
| Storage versioning/soft-delete restore hash check      |          |
| Canonical counts/IDs/aliases/access checks             |          |
| Manual write/review/alias verification                 |          |
| Issues found / follow-up issue                         |          |
| Rollback preserved until (date/owner)                  |          |
```

## Guardrails and approvals

- Verified recovery, explicit owner approval and a rollback plan are required
  before destructive migration, retirement or lifecycle changes affecting
  persistent family data.
- No backup removal purely to hit a cost target; budgets/alerts are not caps.
- Coordinate with #240 (teardown protection), #238/#242 (database mode
  migration), #245 (media lifecycle), #239 (measured spend comparison) and
  [INFRASTRUCTURE_RETIREMENT.md](INFRASTRUCTURE_RETIREMENT.md).
