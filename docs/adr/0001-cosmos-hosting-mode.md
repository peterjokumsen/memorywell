# ADR 0001: Cosmos DB serverless vs provisioned free-tier hosting

- Status: accepted for parameterized deployment; migration pending eligibility and #88 recovery checks
- Issue: #242 (epic #237)
- Date: 2026-12-21

## Context

`infra/modules/cosmos.bicep` currently creates a serverless account with eleven
containers in one shared database. Serverless bills per RU and GB storage
without a fixed provisioned-throughput charge. Azure's provisioned free tier is
a separate provisioned-account offer (one eligible account per subscription,
subject to region/feature limits): it provides a free monthly RU/s and storage
allowance, then charges for overage. The two modes are not interchangeable
without planning; this ADR records the comparison and adds an explicit,
parameterized opt-in.

## Eligibility and feature checks before selecting provisioned/free tier

Confirm these in the target subscription/region before changing `COSMOS_MODE`
or `COSMOS_FREE_TIER`; do not assume them from another region:

1. Subscription free-tier eligibility and whether an account already consumes
   the one-free-tier-account allowance.
2. Target-region availability of the selected account mode and the
   `quantizedFlat` vector index policy on all 11 containers (`memories` uses
   `/embedding`, 1536 dimensions, cosine; see `docs/DB_SCHEMA_CURRENT.md`).
3. Shared database throughput limits: provisioned manual shared throughput
   starts at **400 RU/s** (the template enforces `>= 400`); free-tier allowance
   and overage behavior must be verified against the current Azure pricing page.
   Shared throughput is shared by all 11 containers, so vector queries and CRUD
   compete for the same budget.
4. Account creation/migration procedure and whether an in-place serverless ↔
   provisioned mode switch is supported for the account at that time. Plan for
   export/restore when in-place change is unsupported or unverified.
5. Current regional prices and currency; numbers below are illustrative
   planning assumptions, not observed billing.

## Cost comparison (planning assumptions; verify current pricing)

Illustrative USD assumptions (check official pricing for your region/currency;
taxes/credits excluded):

- **Serverless:** pay per request unit ($/million RU) plus $/GB-month storage.
  Example assumption: $0.25/million RU + $0.25/GB-month.
- **Provisioned:** pay for provisioned RU/s (manual 400 RU/s example ≈
  `400 × $0.008 per 100 RU/s/hour × 730 h ≈ $23.36/month`) plus storage.
  **Free tier (if eligible):** 1,000 RU/s and 25 GB included per month; overage
  billed at provisioned rates. Free tier is provisioned-only.
- Storage is billed separately in both modes (example assumption
  $0.25/GB-month).

| Scenario (illustrative)                        | Serverless (compute + storage) | Provisioned 400 RU/s (no free tier) | Provisioned free tier (eligible)                    |
| ---------------------------------------------- | ------------------------------ | ----------------------------------- | --------------------------------------------------- |
| Idle/no environment (torn down)                | $0                             | $0 when torn down                   | $0 when torn down                                   |
| Idle account with small data, ~1M RU/mo + 1 GB | ~$0.50                         | ~$23.61                             | $0 within allowance                                 |
| Small family, ~20M RU/mo + 2 GB                | ~$5.50                         | ~$23.86                             | $0 within allowance                                 |
| Busy family, ~100M RU/mo + 5 GB                | ~$26.25                        | ~$25.00                             | ~$0.25 overage + storage (verify tax/overage rules) |

**Breakeven / scale thresholds:**

- Against 400 RU/s provisioned, serverless compute equals the fixed charge at
  roughly **93 million RU/month** (~3.1M RU/day) under these assumptions.
  Below that, serverless is cheaper; above it, provisioned (or free tier) wins
  on throughput price, before accounting for throttling and latency.
- With an eligible free tier, provisioned is the cheapest option while within
  1,000 RU/s, 25 GB and the subscription's single-free-account limit. Verify
  that shared 1,000 RU/s across 11 containers keeps p95 vector/cadence latency
  and throttling acceptable; if vector queries saturate it, either stay
  serverless or choose sufficient provisioned throughput.
- **Recommendation:** stay **serverless** by default for idle/light usage.
  Switch to **provisioned + free tier** only after eligibility is confirmed, a
  synthetic vector/partition benchmark (below 1,000 and above 1,000 vectors,
  realistic chronicle partition scopes) shows acceptable p95 latency and no
  cross-tenant leakage, and #88 recovery/restore is verified. If the benchmark
  fails or eligibility is unavailable, retain serverless and document the
  bounded follow-up rather than forcing migration.

## Partitioning and vector query performance checks

The `memories` container is partitioned by `/chronicleId` and stores a
1536-dimensional embedding with `quantizedFlat` cosine index. Queries must scope
to `chronicleId` partition key and filter `contributorId`/visibility before
ranking; never scan cross-household data. Benchmark with synthetic fixtures in
two sizes (for example 500 and 2,000 memory vectors) per chronicle partition,
recording p95 latency, RU/request (`x-ms-request-charge`), recall and throttling
(429s) for serverless vs provisioned shared throughput. Keep the fixture
synthetic and never use real family memories. The implementation hooks and
parity tests for Cosmos vector retrieval are coordinated with #238; this ADR
records the decision thresholds to evaluate.

## Implementation in this change

- Bicep: `cosmos.bicep` accepts `cosmosMode` (`serverless` default or
  `provisioned`), `enableFreeTier` (only applied in provisioned mode) and
  `sharedThroughput` (>= 400). `databases.bicep` wires the parameters and
  outputs the selected mode/free-tier/throughput. Existing serverless default
  and keyless data-plane RBAC remain unchanged.
- Go CLI: `COSMOS_MODE` (default `serverless`), `COSMOS_FREE_TIER` (default
  false) and `COSMOS_SHARED_THROUGHPUT` (default 400) are validated before the
  databases deployment and passed as Bicep parameters. Invalid combinations
  (unknown mode, free tier with serverless, throughput below 400) fail before
  any deployment.
- Expected vs observed: expected costs are the planning table above; observed
  costs come only from `memwell cost` and the baseline/after report in
  `docs/HOSTING.md`. No observed live cost data is claimed here.

## Migration and rollback sequencing

1. Do not replace an existing Cosmos account in place without explicit owner
   approval and verified recovery (#88). Verify backups/export.
2. Create the target-mode account with `COSMOS_MODE=provisioned` and
   `COSMOS_FREE_TIER` where eligible (or serverless if rolling back), in a new
   resource/account deployment; keep the existing account untouched.
3. Recreate database/containers with the same partition keys and vector policy;
   export/reconcile households, chronicles, contributors, invites, memories,
   transcripts, flags, alias history, digests and leases; rebuild embeddings as
   required and compare counts/IDs/aliases.
4. Preserve access control: `disableLocalAuth: true` and the identity's Cosmos
   Data Contributor role scoped to the database. Update app/CLI templates and
   outputs only after reconciliation succeeds.
5. Run the isolated restore/reconciliation drill and synthetic vector/partition
   benchmark; deploy behind a documented switch and keep the old account for
   rollback. Decommission the old account only with explicit approval and after
   the comparison billing window confirms savings.

## Consequences

- Both modes are deployable and testable without touching live resources.
- Serverless remains the safe default; free-tier savings require owner-verified
  eligibility, benchmark evidence and a protected migration path.
- Follow-up: capture actual #239 spend and run the #238 vector benchmark before
  any production account cutover.
