import { existsSync, readFileSync } from 'node:fs';
import { sanitizeLabel, sanitizeToken } from './sanitize';
import { summarizeValues, type StatsSummary } from './stats';

const TRACE_ID = /^[0-9a-f]{32}$/;
const REVISION = /^[0-9a-f]{7,40}$/i;

export interface TelemetryRoleSummary {
  role: string;
  count: number;
  failures: number;
  duration: StatsSummary;
}

export interface TelemetrySummary {
  status: 'provided' | 'unavailable';
  reason: string | null;
  source: string | null;
  totalSpans: number;
  matchedSpans: number;
  unmatchedSpans: number;
  invalidSpans: number;
  roles: TelemetryRoleSummary[];
  cosmos: {
    calls: number;
    totalRequestCharge: number | null;
    maxRequestCharge: number | null;
    throttled: number;
    failures: number;
    duration: StatsSummary;
  };
  coldStart: {
    observedSpans: number;
    verifiedColdWorker: boolean | null;
    note: string;
  };
  deployment: {
    observedRevisions: string[];
    runRevision: string | null;
    matchesRun: boolean | null;
  };
}

export interface TelemetryOptions {
  traceIds: ReadonlySet<string>;
  runRevision: string | null;
}

interface SpanData {
  traceId: string | null;
  role: string;
  durationMs: number | null;
  failed: boolean;
  cosmos: boolean;
  throttled: boolean;
  requestCharge: number | null;
  coldStart: boolean | null;
  revision: string | null;
}

interface Accumulator {
  totalSpans: number;
  matchedSpans: number;
  invalidSpans: number;
  roles: Map<string, { calls: number; durations: number[]; failures: number }>;
  cosmosDurations: number[];
  cosmosCalls: number;
  cosmosFailures: number;
  throttled: number;
  requestCharges: number[];
  coldStartObserved: number;
  coldStartAny: boolean;
  revisions: Set<string>;
}

const COLD_START_NOTE =
  'idle-first requests are not treated as verified cold worker starts without matched telemetry';

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function readNumber(value: unknown): number | null {
  if (typeof value === 'number' && Number.isFinite(value) && value >= 0) return value;
  if (typeof value === 'string' && /^\d+(?:\.\d+)?$/.test(value.trim())) {
    const parsed = Number(value.trim());
    return Number.isFinite(parsed) ? parsed : null;
  }
  return null;
}

function readRevision(value: unknown): string | null {
  if (typeof value !== 'string') return null;
  const trimmed = value.trim();
  return REVISION.test(trimmed) ? trimmed.toLowerCase() : null;
}

function readTraceId(value: unknown): string | null {
  if (typeof value !== 'string') return null;
  const normalized = value.trim().toLowerCase();
  return TRACE_ID.test(normalized) ? normalized : null;
}

function readStatusCode(span: Record<string, unknown>): number | null {
  const value = span['statusCode'] ?? span['resultCode'] ?? span['status'];
  if (typeof value === 'number' && Number.isFinite(value)) return value;
  if (typeof value === 'string' && /^\d{3}$/.test(value.trim())) {
    return Number(value.trim());
  }
  return null;
}

function readFailure(span: Record<string, unknown>, statusCode: number | null): boolean {
  const success = span['success'];
  if (typeof success === 'boolean') return !success;
  return statusCode !== null && statusCode >= 400;
}

function isCosmosSpan(span: Record<string, unknown>): boolean {
  const values = [span['type'], span['dependencyType'], span['target'], span['category']];
  return values.some((value) => typeof value === 'string' && /cosmos/i.test(value));
}

function readColdStart(span: Record<string, unknown>): boolean | null {
  const value = span['coldStart'] ?? span['cold_start'];
  return typeof value === 'boolean' ? value : null;
}

function parseSpan(value: unknown): SpanData | null {
  if (!isRecord(value)) return null;
  const statusCode = readStatusCode(value);
  const typeText = sanitizeLabel(value['name'], 160) ?? '';
  return {
    traceId: readTraceId(value['traceId'] ?? value['operation_Id']),
    role: sanitizeToken(value['role'] ?? value['cloud_RoleName'] ?? value['service']) ?? 'unknown',
    durationMs: readNumber(value['durationMs'] ?? value['duration']),
    failed: readFailure(value, statusCode),
    cosmos: isCosmosSpan(value) || /cosmos/i.test(typeText),
    throttled: value['throttled'] === true || statusCode === 429,
    requestCharge: readNumber(value['requestCharge'] ?? value['ru']),
    coldStart: readColdStart(value),
    revision: readRevision(value['deploymentRevision'] ?? value['revision']),
  };
}

function createAccumulator(): Accumulator {
  return {
    totalSpans: 0,
    matchedSpans: 0,
    invalidSpans: 0,
    roles: new Map(),
    cosmosDurations: [],
    cosmosCalls: 0,
    cosmosFailures: 0,
    throttled: 0,
    requestCharges: [],
    coldStartObserved: 0,
    coldStartAny: false,
    revisions: new Set(),
  };
}

function addMatchedSpan(
  span: SpanData,
  accumulator: Accumulator,
  traceIds: ReadonlySet<string>,
): void {
  accumulator.totalSpans += 1;
  if (span.revision) accumulator.revisions.add(span.revision);
  const matched = span.traceId !== null && traceIds.has(span.traceId);
  if (!matched) return;
  accumulator.matchedSpans += 1;
  const role = accumulator.roles.get(span.role) ?? { calls: 0, durations: [], failures: 0 };
  role.calls += 1;
  if (span.durationMs !== null) role.durations.push(span.durationMs);
  if (span.failed) role.failures += 1;
  accumulator.roles.set(span.role, role);
  if (span.cosmos) {
    accumulator.cosmosCalls += 1;
    if (span.durationMs !== null) accumulator.cosmosDurations.push(span.durationMs);
    if (span.failed) accumulator.cosmosFailures += 1;
    if (span.throttled) accumulator.throttled += 1;
    if (span.requestCharge !== null) accumulator.requestCharges.push(span.requestCharge);
  }
  accumulateColdStart(span, accumulator);
}

function accumulateColdStart(span: SpanData, accumulator: Accumulator): void {
  if (span.coldStart === null) return;
  accumulator.coldStartObserved += 1;
  if (span.coldStart) accumulator.coldStartAny = true;
}

function readSpans(payload: unknown): {
  spans: unknown[];
  source: string | null;
  revision: string | null;
} {
  if (Array.isArray(payload)) {
    return { spans: payload, source: null, revision: null };
  }
  if (!isRecord(payload)) return { spans: [], source: null, revision: null };
  return {
    spans: Array.isArray(payload['spans']) ? payload['spans'] : [],
    source: sanitizeLabel(payload['source'], 48),
    revision: readRevision(payload['deploymentRevision'] ?? payload['revision']),
  };
}

function unavailableSummary(reason: string, runRevision: string | null): TelemetrySummary {
  return {
    status: 'unavailable',
    reason,
    source: null,
    totalSpans: 0,
    matchedSpans: 0,
    unmatchedSpans: 0,
    invalidSpans: 0,
    roles: [],
    cosmos: {
      calls: 0,
      totalRequestCharge: null,
      maxRequestCharge: null,
      throttled: 0,
      failures: 0,
      duration: summarizeValues([]),
    },
    coldStart: {
      observedSpans: 0,
      verifiedColdWorker: null,
      note: COLD_START_NOTE,
    },
    deployment: {
      observedRevisions: [],
      runRevision,
      matchesRun: null,
    },
  };
}

export function summarizeTelemetry(payload: unknown, options: TelemetryOptions): TelemetrySummary {
  const parsed = readSpans(payload);
  const accumulator = createAccumulator();
  if (parsed.revision) accumulator.revisions.add(parsed.revision);
  for (const rawSpan of parsed.spans) {
    const span = parseSpan(rawSpan);
    if (span === null) {
      accumulator.invalidSpans += 1;
      continue;
    }
    addMatchedSpan(span, accumulator, options.traceIds);
  }
  const roles = [...accumulator.roles.entries()]
    .map(([role, data]) => ({
      role,
      count: data.calls,
      failures: data.failures,
      duration: summarizeValues(data.durations),
    }))
    .sort((left, right) => left.role.localeCompare(right.role));
  const observedRevisions = [...accumulator.revisions].sort((left, right) =>
    left.localeCompare(right),
  );
  return {
    status: 'provided',
    reason: accumulator.matchedSpans === 0 ? 'no-correlated-spans' : null,
    source: parsed.source,
    totalSpans: accumulator.totalSpans,
    matchedSpans: accumulator.matchedSpans,
    unmatchedSpans: accumulator.totalSpans - accumulator.matchedSpans,
    invalidSpans: accumulator.invalidSpans,
    roles,
    cosmos: {
      calls: accumulator.cosmosCalls,
      totalRequestCharge: accumulator.requestCharges.length
        ? Math.round(accumulator.requestCharges.reduce((sum, value) => sum + value, 0) * 100) / 100
        : null,
      maxRequestCharge: accumulator.requestCharges.length
        ? Math.max(...accumulator.requestCharges)
        : null,
      throttled: accumulator.throttled,
      failures: accumulator.cosmosFailures,
      duration: summarizeValues(accumulator.cosmosDurations),
    },
    coldStart: {
      observedSpans: accumulator.coldStartObserved,
      verifiedColdWorker: accumulator.coldStartObserved === 0 ? null : accumulator.coldStartAny,
      note: COLD_START_NOTE,
    },
    deployment: {
      observedRevisions,
      runRevision: options.runRevision,
      matchesRun:
        options.runRevision && observedRevisions.length > 0
          ? observedRevisions.includes(options.runRevision)
          : null,
    },
  };
}

export function loadTelemetrySummary(
  filePath: string | null,
  options: TelemetryOptions,
): TelemetrySummary {
  if (filePath === null) return unavailableSummary('not-configured', options.runRevision);
  if (!existsSync(filePath)) return unavailableSummary('file-not-found', options.runRevision);
  try {
    const parsed: unknown = JSON.parse(readFileSync(filePath, 'utf8'));
    return summarizeTelemetry(parsed, options);
  } catch {
    return unavailableSummary('unreadable-export', options.runRevision);
  }
}
