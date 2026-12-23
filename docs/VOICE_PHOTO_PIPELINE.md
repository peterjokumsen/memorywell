# Voice and photo pipeline

## Provisioned resources

`infra/modules/storage.bicep` defines private blob containers and a lifecycle
management policy:

| Container                              | Class               | Purpose                                                                            | Lifecycle                                                                               |
| -------------------------------------- | ------------------- | ---------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------- |
| `photos`                               | Canonical original  | Irreplaceable family photos                                                        | Never auto-expired or tiered by lifecycle policy                                        |
| `voice-notes`                          | Canonical original  | Irreplaceable voice recordings                                                     | Never auto-expired or tiered by lifecycle policy                                        |
| `media-derived`                        | Derived/regenerable | Thumbnails, optimized display media, waveform/transcripts generated from originals | Tiered to Cool then Cold; never deleted by lifecycle policy                             |
| `temporary-uploads`                    | Temporary staging   | Incomplete/resumable upload staging only                                           | Expired after the environment retention window (recoverable via soft delete/versioning) |
| `eventgrid-dlq`                        | Operational         | Event Grid dead-letter capture                                                     | Not lifecycle-expired; follow DLQ runbook                                               |
| `app-package-func-*`, `bff-deployment` | Deployment packages | Function/BFF deployment artifacts                                                  | Managed by deployment publish/cleanup, not media lifecycle                              |

Blob service properties keep **versioning** and **soft delete** (blobs and
containers) enabled with the environment soft-delete window so accidental
deletion of originals or derivatives is recoverable. Container public access is
disabled; canonical originals are never expired by an automatic policy.

## Current code

- `backends/bff` exposes `POST /api/uploads` (compatibility metadata endpoint),
  but currently reads the request body, returns filename/size metadata and
  emits the `voice.received` event; it does not persist the file to Blob
  Storage (the real upload flow remains #109).
- `backends/workers/queue_transcription` receives `voice.received` from the
  `transcription` Storage Queue (direct Event Grid delivery) and logs
  metadata-only fields. It does not currently call a speech-to-text service or
  write a transcript (owned by #109).
- Photo upload, compression, retrieval and derivative generation are not wired
  end-to-end. #109 owns the real upload/retrieval implementation and must use
  the canonical vs derived classification below.

## Intended flow

1. Accept an authenticated upload into `temporary-uploads` using a
   deterministic, retry-safe blob name and validate content type/size.
2. On completion, copy/commit the canonical original to `photos` or
   `voice-notes` (never overwrite an existing original; use immutable IDs and
   verify hash/size).
3. Generate derivatives (thumbnail/optimized media) into `media-derived` with
   deterministic names derived from the original ID and generator version so
   retries do not duplicate artifacts. Remove the staging blob only after the
   canonical commit and derivative step succeed; cleanup of orphaned
   `temporary-uploads` blobs is allowed only through the recoverable lifecycle
   policy (soft delete/versioning retained).
4. Enqueue transcription for voice notes; cache successful transcription by
   stable content hash/model version and reuse on retry (see #244/#109).
5. Serve media only through authenticated retrieval (identity/authorization
   check before a short-lived read URL/SAS or streamed response), preserving
   household/chronicle isolation. No public container access or public URLs.

## Lifecycle and storage tiers

The management policy uses environment-specific windows passed from
`infra/foundation.bicep`:

| Setting                          | Dev     | Non-dev  |
| -------------------------------- | ------- | -------- |
| Soft delete/versioning retention | 30 days | 30 days  |
| `media-derived/` to Cool         | 7 days  | 30 days  |
| `media-derived/` to Cold         | 30 days | 180 days |
| `temporary-uploads/` expiry      | 1 day   | 7 days   |

- **Archive** is intentionally not used for media: rehydration can take hours,
  which conflicts with family timeline access and restore guarantees. Cool/Cold
  tiers retain immediate metadata access and reasonable retrieval latency.
- Canonical originals and required backups are never selected by the expiry or
  tiering rules. If an approved retention policy later tiers originals, it must
  preserve authorized retrieval/export/restore and be validated first.
- Rehydration from Cold (or a future Archive policy) is an explicit operation:
  promote the blob back to Hot/Cool (`az storage blob set-tier --tier Hot` with
  managed identity/RBAC) or read through the authenticated BFF, then verify
  hash/fidelity against the canonical original. Document the rehydration
  request and expected latency; do not assume archive tiers are instantly
  readable.
- Restoration path: use soft-delete/version restore in the same account for
  accidental deletion; use the #88 backup/restore runbook and isolated drill
  for account-level recovery. Reconciliation should compare original blob
  names/IDs, hashes/sizes, metadata links and derivative regeneration.

## Cost assumptions and measurement

Storage cost is driven by stored bytes, write/list/read operations, egress and
retrieval/early-deletion charges. A stored photo/voice original typically
costs much less per month than the fixed database/compute baseline, while
large derived video/optimized media and repeated reads/egress can dominate.
Assumptions to verify with current regional Azure pricing (do not present as
observed spend):

- Canonical originals: retained in Hot for routine family access; cost is
  bytes × Hot storage rate plus upload/download operations and egress.
- Derivatives: regenerable; Cool after the cooling window and Cold after the
  cold window reduce idle per-GB cost, at a small retrieval cost and minimum
  cool/cold duration (verify early-deletion charges before changing windows).
- Temporary uploads: short-lived; expiry limits orphaned bytes after failed
  resumable uploads while soft delete keeps a recovery window.
- Egress/read amplification: thumbnail/optimized derivatives reduce timeline
  bytes and device egress compared with serving full originals; avoid duplicate
  artifacts with deterministic names/content hashes.

Measure before/after with `memwell cost --days 30 --format markdown` grouped by
resource and service/meter, plus storage metrics for container bytes and
transaction counts. Keep synthetic fixtures and controlled live validation only;
never delete real originals to hit a budget.

## Verification plan

- Bicep compile: `BICEP_MODE=bicep ./tools/shims/validate bicep`.
- Synthetic non-dev/prod deployment (owner-approved maintenance window): upload
  fixture blobs to each container, advance/observe lifecycle transitions
  (`media-derived/` Cool/Cold), verify temporary upload expiry and soft-delete
  recovery, and confirm canonical `photos/`/`voice-notes/` have no delete rule.
- Authorized retrieval tests: household/chronicle/contributor isolation,
  unauthenticated rejection, short-lived read URL expiry/scope.
- Export/restore drill (#88): restore an isolated account/blob snapshot, verify
  original hashes/fidelity, metadata links, derivative regeneration and
  rehydration.
- Cost check: record expected vs observed blob bytes/operations/egress and
  before/after `memwell cost` report alongside #239.
