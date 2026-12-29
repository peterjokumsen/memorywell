export type PerfCohort = 'cold' | 'warm' | 'idle-first';

export type PerfJourney = 'public-landing' | 'authenticated-dashboard' | 'authenticated-navigation';

export interface PerfRequestRecord {
  method: string;
  path: string;
  resourceType: string;
  status: number | null;
  ok: boolean;
  durationMs: number | null;
  waitMs: number | null;
  receiveMs: number | null;
  bytes: number | null;
  cacheControl: string | null;
  fromServiceWorker: boolean;
  traceId: string | null;
}

export interface PerfSampleMetrics {
  ttfbMs: number | null;
  fcpMs: number | null;
  lcpMs: number | null;
  cls: number | null;
  shellVisibleMs: number | null;
  contentReadyMs: number | null;
  dataReadyMs: number | null;
  loadEventMs: number | null;
  transferBytes: number | null;
  cacheHits: number | null;
  resourceCount: number | null;
}

export interface PerfSample {
  schemaVersion: 1;
  cohort: PerfCohort;
  journey: PerfJourney;
  repetition: number;
  startedAt: string;
  baseOrigin: string;
  auth: boolean;
  browserVersion: string;
  deploymentRevision: string | null;
  deploymentEnvironment: string | null;
  metrics: PerfSampleMetrics;
  requests: PerfRequestRecord[];
  remoteOrigins: string[];
  errors: string[];
  traceIds: string[];
  notes: string[];
}

export const PERF_METRIC_KEYS = [
  'ttfbMs',
  'fcpMs',
  'lcpMs',
  'cls',
  'shellVisibleMs',
  'contentReadyMs',
  'dataReadyMs',
  'loadEventMs',
  'transferBytes',
  'cacheHits',
  'resourceCount',
] as const;

export interface ParsedSampleResult {
  samples: PerfSample[];
  invalidFiles: number;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function isCohort(value: unknown): value is PerfCohort {
  return value === 'cold' || value === 'warm' || value === 'idle-first';
}

function isJourney(value: unknown): value is PerfJourney {
  return (
    value === 'public-landing' ||
    value === 'authenticated-dashboard' ||
    value === 'authenticated-navigation'
  );
}

export function isPerfSample(value: unknown): value is PerfSample {
  if (!isRecord(value)) return false;
  if (value['schemaVersion'] !== 1) return false;
  if (!isCohort(value['cohort']) || !isJourney(value['journey'])) return false;
  if (typeof value['startedAt'] !== 'string') return false;
  if (!isRecord(value['metrics']) || !Array.isArray(value['requests'])) return false;
  if (!Array.isArray(value['errors']) || !Array.isArray(value['traceIds'])) return false;
  return typeof value['baseOrigin'] === 'string';
}
