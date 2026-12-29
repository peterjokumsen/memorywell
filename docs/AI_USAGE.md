# AI usage, quotas and caching (#244)

## Instrumentation and privacy

- `AiUsageTracker` records each model call by **pseudonymous household hash**
  (SHA-256 with a local prefix; raw household IDs are never stored/logged),
  agent (`curator`, `guardian`, `prompter`, `rag`, `embedding`,
  `transcription`, or `unknown`), model/deployment, kind (chat/embedding/audio),
  request count, prompt/completion/total tokens, audio seconds, pricing version
  and estimated cost.
- `AzureOpenAiChatCompletionClient` and `AzureOpenAiEmbeddingClient` parse
  provider `usage` fields and complete a quota lease; failed HTTP calls release
  reserved cost while still counting the request. Audio duration/cost support is
  exposed through `AiUsageKind.Audio`/`AiPricing.EstimateAudio` for the
  transcription path.
- Structured usage logs contain only pricing version, household hash, agent,
  model, token/audio counts, request count and estimated cost. Memory content,
  prompts, API keys, aliases and personal details are never logged.
- Pricing estimates are versioned (`AiPricing.Version = "2026-12"`); the table
  below is a planning assumption, verify current provider pricing before
  treating estimates as billing:

| Kind      | Model (assumption)                | Rate                                              |
| --------- | --------------------------------- | ------------------------------------------------- |
| Chat      | `gpt-4o-mini`                     | $0.15 / 1M input tokens, $0.60 / 1M output tokens |
| Chat      | `gpt-4o`                          | $2.50 / 1M input, $10.00 / 1M output              |
| Embedding | `text-embedding-3-small`          | $0.02 / 1M input tokens                           |
| Audio     | `whisper-1` / `gpt-4o-transcribe` | $0.006 / audio minute                             |

## Configurable quotas and user-facing behavior

Defaults are conservative and configurable through environment/app settings
(see `AiQuotaOptions.FromConfiguration`):

| Setting                                                          | Default | Meaning                                                           |
| ---------------------------------------------------------------- | ------- | ----------------------------------------------------------------- |
| `AI_DAILY_COST_LIMIT_PER_HOUSEHOLD`                              | `1.00`  | Estimated USD-equivalent cost/day per pseudonymous household      |
| `AI_DAILY_REQUEST_LIMIT_PER_HOUSEHOLD`                           | `500`   | Requests/day per household                                        |
| `AI_DAILY_COST_LIMIT_PER_AGENT`                                  | `1.00`  | Default agent cost limit/day per household                        |
| `AI_DAILY_REQUEST_LIMIT_PER_AGENT`                               | `500`   | Default agent request limit/day per household                     |
| `AI_DAILY_COST_LIMIT_<AGENT>` / `AI_DAILY_REQUEST_LIMIT_<AGENT>` | unset   | Optional per-agent override (e.g. `..._GUARDIAN`)                 |
| `AI_ESTIMATED_CALL_COST`                                         | `0.01`  | Pre-call reservation to prevent concurrent quota oversubscription |

Quota windows reset by UTC calendar day; reservations are made atomically
under a lock so concurrent calls cannot oversubscribe a limit. Limits `<= 0`
are treated as unlimited.

Behavior when exceeded:

- **Prompt endpoint** (`POST /api/prompts/generate` on the BFF) returns HTTP **429** with
  `code: ai_quota_exceeded` and a clear retry-later message; it never includes
  memory text or prompt content.
- **Memory capture** (`POST /api/memories` or legacy-compatible `POST /api/memories/record`, shared Core processing): memory is still
  persisted durably when AI quota is exceeded or the model is
  unconfigured/unavailable. Metadata extraction falls back to deterministic
  `uncategorized` extraction with the date defaulting to the current UTC date
  when no date is extracted; embedding is left null for the retry/change-feed
  path to fill after quota resets or model availability returns. If Guardian
  scoring is quota-blocked or unavailable, the memory is saved with
  `GuardianStatus=quota-deferred`, `ChangeFeedProcessed=false` and a
  deterministic `memory.flagged` event (reason `ai-quota-deferred`) is emitted
  so required safety review/queue work is visible rather than silently skipped.
  Change-feed deferrals persist a bounded `ChangeFeedAttempts` counter and
  stop self-triggering writes at the attempt cap. Ordinary change-feed
  deliveries check eligibility before any embedding/Guardian AI call, so
  exhausted records do no AI work on unrelated updates. The daily
  `timer_cadence` run retries a bounded batch (at most 5) of exhausted
  deferred records once each without requiring another change-feed delivery;
  successful recovery resets the counter, and failed recovery attempts keep
  the exhausted state without emitting duplicate flagged events.
- **Cadence prompts** continue to persist an idempotent prompt record with
  `question=null` when quota is exceeded, so cadence scheduling is not lost.

## Caching and deduplication

- **Embeddings:** `CachingEmbeddingClient` keys by model version + pseudonymous
  household hash + SHA-256(content). Raw memory text is never stored in the
  cache key; the cache is bounded (`maxEntries`, clears oldest batch when full)
  and returns copies. Concurrent callers share one in-flight task; failures are
  evicted so retries call the model again; changing content or model version
  invalidates. Household hash isolation prevents cross-household cache reuse.
- **Transcriptions:** `TranscriptionResultCache` keys by model version +
  household pseudonym + stable content hash, deduplicates concurrent runs and
  reuses successful results on retry; failures are retried, and content/model
  changes miss the cache. Use content/model hashes only in logs/metadata.
- **Delivery/replay:** repeated memory processing upserts by deterministic IDs;
  cache reuse on repeated embeddings/transcriptions avoids duplicate model
  calls. Tests cover concurrent callers, failures/retry, invalidation and
  cross-household isolation.

## Prompt and RAG scope constraints

- Prompts remain curated (`Curator.ExtractionSystem`, `Guardian.ScoringSystem`,
  `Persona` options) with deterministic alias validation (`Guardian.ValidateAlias`)
  and deterministic fallback only for quota/degraded model availability.
- RAG retrieval is scoped to chronicle + contributor (and household when
  provided) and excludes deleted or unembedded memories before ranking;
  prompts use top-5 relevant memories
  (`PromptContextService`) and do not include raw household/prompt secrets.
- Model choices should be benchmarked against representative synthetic family
  memory/Guardian/alias/transcription fixtures before changing deployments;
  compare quality/flag assertions and cost with the usage report.

## Before/after planning comparison

Expected numbers below are planning estimates with the versioned table above,
not observed billing; capture actual usage via `AiUsageTracker.GetRecords()`/
logs and `memwell cost` before/after a representative window.

| Representative synthetic workload                   | Before controls (calls)      | With controls (calls / estimated cost)                                                                        |
| --------------------------------------------------- | ---------------------------- | ------------------------------------------------------------------------------------------------------------- |
| 1 new memory (Curator + embedding + Guardian)       | 3 model calls, no cap        | 3 calls, ~$0.00015 at planning rates (no cache)                                                               |
| Same memory retried/replayed with identical content | 3 duplicate calls            | 0 new embedding calls (cache hit); repeated processed delivery skipped by idempotency guards                  |
| 10 concurrent identical transcription retries       | up to 10 transcription calls | 1 transcription call, cached result reused                                                                    |
| 100 new small memories/day                          | ~300 calls, uncapped         | ~300 calls, ~$0.015 estimated; blocked at configured household/agent quota with durable capture/flag fallback |
| Quota exhausted household                           | calls still attempted        | prompt returns 429; memory capture preserved with deferred safety flag; no silent data loss                   |

## Verification

Tests in `backends/core/tests/test_ai_usage.py` and `backends/core/tests/test_ai_usage.py` (client/usage parity) cover pricing version,
pseudonymous/agent records, quota/reset/per-agent/concurrency, failed-call
release, client token usage/quota enforcement, embedding/transcription cache
dedupe/failure/invalidation/household isolation, and memory capture fallback
with `quota-deferred` safety flag. Existing BFF/Core/Workers tests cover user
endpoints and normal processing; update docs/env when defaults change.
