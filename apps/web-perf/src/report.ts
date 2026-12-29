import { mkdirSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { PERF_METRIC_KEYS, type PerfCohort, type PerfJourney, type PerfSample } from './sample';
import { summarizeValues, type StatsSummary } from './stats';
import type { TelemetrySummary } from './telemetry';

export interface ReportMetadata {
  runId: string;
  baseOrigin: string;
  authEnabled: boolean;
  authReason: string | null;
  deploymentRevision: string | null;
  deploymentEnvironment: string | null;
  repetitions: number;
  idleWaitMs: number;
  idleRepetitions: number;
  telemetry: TelemetrySummary;
  generatedAt?: string;
  invalidSampleFiles?: number;
}

export interface ApiPathSummary {
  path: string;
  requestCount: number;
  failures: number;
  statuses: Record<string, number>;
  duration: StatsSummary;
  bytes: StatsSummary;
}

export interface SummaryGroup {
  journey: PerfJourney;
  cohort: PerfCohort;
  sampleCount: number;
  smallSample: boolean;
  metrics: Record<string, StatsSummary>;
  requestCount: StatsSummary;
  transferBytes: StatsSummary;
  apiRequestDuration: StatsSummary;
  apiPaths: ApiPathSummary[];
  cacheHitRate: number | null;
  errorSamples: number;
  errorCategories: Array<{ category: string; count: number }>;
  remoteOrigins: string[];
}

export interface BudgetResult {
  id: string;
  description: string;
  metric: string;
  statistic: 'p95';
  thresholdMs: number;
  observedMs: number | null;
  sampleCount: number;
  met: boolean | null;
  smallSample: boolean;
  note: string | null;
}

export interface PerfReport {
  schemaVersion: 1;
  generatedAt: string;
  run: {
    id: string;
    baseOrigin: string;
    deploymentRevision: string | null;
    deploymentEnvironment: string | null;
    repetitions: number;
    idleWaitMs: number;
    idleRepetitions: number;
    invalidSampleFiles: number;
  };
  availability: {
    publicLanding: { status: 'measured' | 'unavailable'; reason: string | null };
    authenticated: {
      status: 'measured' | 'unavailable' | 'not-configured';
      reason: string | null;
    };
    telemetry: { status: 'provided' | 'unavailable'; reason: string | null };
  };
  environment: {
    browserVersions: string[];
    viewport: string;
    network: string;
  };
  budgets: BudgetResult[];
  summary: {
    sampleCount: number;
    groupCount: number;
    groups: SummaryGroup[];
  };
  samples: PerfSample[];
  telemetry: TelemetrySummary;
  limitations: string[];
}

const JOURNEY_ORDER: PerfJourney[] = [
  'public-landing',
  'authenticated-dashboard',
  'authenticated-navigation',
];
const COHORT_ORDER: PerfCohort[] = ['cold', 'warm', 'idle-first'];
const SMALL_SAMPLE_LIMIT = 5;

const DEFAULT_LIMITATIONS = [
  'Compare runs only at the same location, browser version, network conditions, dataset and deployment revision.',
  'Percentiles from small sample counts are descriptive; p95 is unstable when n<5.',
  'Idle-first workflow delays are not proof of a cold worker start without matched telemetry cold-start spans.',
  'The benchmark performs read-only GET navigations only; it does not mutate data, call AI endpoints or apply load.',
  'Reports contain sanitized paths and aggregate metrics only; request/response bodies, cookies, headers, credentials and auth state are never written.',
];

function isApiPath(path: string): boolean {
  return path === '/api' || path.startsWith('/api/');
}

function compareSampleOrder(left: PerfSample, right: PerfSample): number {
  const journeyDelta = JOURNEY_ORDER.indexOf(left.journey) - JOURNEY_ORDER.indexOf(right.journey);
  if (journeyDelta !== 0) return journeyDelta;
  const cohortDelta = COHORT_ORDER.indexOf(left.cohort) - COHORT_ORDER.indexOf(right.cohort);
  if (cohortDelta !== 0) return cohortDelta;
  return left.repetition - right.repetition || left.startedAt.localeCompare(right.startedAt);
}

function errorCategoriesFor(
  samples: readonly PerfSample[],
): Array<{ category: string; count: number }> {
  const counts = new Map<string, number>();
  for (const sample of samples) {
    for (const error of sample.errors) {
      counts.set(error, (counts.get(error) ?? 0) + 1);
    }
  }
  return [...counts.entries()]
    .map(([category, count]) => ({ category, count }))
    .sort((left, right) => right.count - left.count || left.category.localeCompare(right.category));
}

interface ApiPathAccumulator {
  durations: number[];
  bytes: number[];
  statuses: Map<string, number>;
  failures: number;
}

type PerfRequest = PerfSample['requests'][number];

function recordApiRequest(byPath: Map<string, ApiPathAccumulator>, request: PerfRequest): void {
  if (!isApiPath(request.path)) return;
  const entry: ApiPathAccumulator = byPath.get(request.path) ?? {
    durations: [],
    bytes: [],
    statuses: new Map<string, number>(),
    failures: 0,
  };
  if (request.durationMs !== null) entry.durations.push(request.durationMs);
  if (request.bytes !== null) entry.bytes.push(request.bytes);
  const status = request.status === null ? 'failed' : String(request.status);
  entry.statuses.set(status, (entry.statuses.get(status) ?? 0) + 1);
  if (!request.ok) entry.failures += 1;
  byPath.set(request.path, entry);
}

function summarizeApiPaths(samples: readonly PerfSample[]): ApiPathSummary[] {
  const byPath = new Map<string, ApiPathAccumulator>();
  for (const sample of samples) {
    for (const request of sample.requests) recordApiRequest(byPath, request);
  }
  return [...byPath.entries()]
    .map(([path, data]) => ({
      path,
      requestCount: [...data.statuses.values()].reduce((sum, value) => sum + value, 0),
      failures: data.failures,
      statuses: Object.fromEntries(
        [...data.statuses.entries()].sort(([left], [right]) => left.localeCompare(right)),
      ),
      duration: summarizeValues(data.durations),
      bytes: summarizeValues(data.bytes),
    }))
    .sort((left, right) => left.path.localeCompare(right.path));
}

function summarizeGroup(
  journey: PerfJourney,
  cohort: PerfCohort,
  samples: readonly PerfSample[],
): SummaryGroup {
  const metrics: Record<string, StatsSummary> = {};
  for (const key of PERF_METRIC_KEYS) {
    metrics[key] = summarizeValues(samples.map((sample) => sample.metrics[key]));
  }
  const apiRequests = samples.flatMap((sample) =>
    sample.requests.filter((request) => isApiPath(request.path)),
  );
  const totalCacheHits = samples.reduce((sum, sample) => sum + (sample.metrics.cacheHits ?? 0), 0);
  const totalResources = samples.reduce(
    (sum, sample) => sum + (sample.metrics.resourceCount ?? 0),
    0,
  );
  return {
    journey,
    cohort,
    sampleCount: samples.length,
    smallSample: samples.length > 0 && samples.length < SMALL_SAMPLE_LIMIT,
    metrics,
    requestCount: summarizeValues(samples.map((sample) => sample.requests.length)),
    transferBytes: summarizeValues(samples.map((sample) => sample.metrics.transferBytes)),
    apiRequestDuration: summarizeValues(apiRequests.map((request) => request.durationMs)),
    apiPaths: summarizeApiPaths(samples),
    cacheHitRate:
      totalResources > 0 ? Math.round((totalCacheHits / totalResources) * 1000) / 10 : null,
    errorSamples: samples.filter((sample) => sample.errors.length > 0).length,
    errorCategories: errorCategoriesFor(samples),
    remoteOrigins: [...new Set(samples.flatMap((sample) => sample.remoteOrigins))].sort(
      (left, right) => left.localeCompare(right),
    ),
  };
}

function groupSamples(samples: readonly PerfSample[]): SummaryGroup[] {
  const groups = new Map<
    string,
    { journey: PerfJourney; cohort: PerfCohort; samples: PerfSample[] }
  >();
  for (const sample of [...samples].sort(compareSampleOrder)) {
    const key = `${sample.journey}\u001f${sample.cohort}`;
    const group = groups.get(key) ?? {
      journey: sample.journey,
      cohort: sample.cohort,
      samples: [],
    };
    group.samples.push(sample);
    groups.set(key, group);
  }
  return [...groups.values()].map(({ journey, cohort, samples: group }) =>
    summarizeGroup(journey, cohort, group),
  );
}

function budgetResult(
  id: string,
  description: string,
  metric: string,
  thresholdMs: number,
  values: number[],
): BudgetResult {
  const stats = summarizeValues(values);
  if (stats.count === 0 || stats.p95 === null) {
    return {
      id,
      description,
      metric,
      statistic: 'p95',
      thresholdMs,
      observedMs: null,
      sampleCount: stats.count,
      met: null,
      smallSample: false,
      note: 'No matching samples were captured.',
    };
  }
  const smallSample = stats.count < SMALL_SAMPLE_LIMIT;
  return {
    id,
    description,
    metric,
    statistic: 'p95',
    thresholdMs,
    observedMs: stats.p95,
    sampleCount: stats.count,
    met: stats.p95 < thresholdMs,
    smallSample,
    note: smallSample ? 'Small sample (n<5); p95 is descriptive and may be unstable.' : null,
  };
}

function metricValues(
  samples: readonly PerfSample[],
  metric: keyof PerfSample['metrics'],
): number[] {
  return samples
    .map((sample) => sample.metrics[metric])
    .filter((value): value is number => typeof value === 'number' && Number.isFinite(value));
}

function evaluateBudgets(samples: readonly PerfSample[]): BudgetResult[] {
  const visibleSamples = samples.filter(
    (sample) => sample.journey === 'public-landing' && sample.cohort !== 'idle-first',
  );
  const warm = samples.filter((sample) => sample.cohort === 'warm');
  const warmApiDurations = warm
    .flatMap((sample) => sample.requests)
    .filter((request) => isApiPath(request.path))
    .map((request) => request.durationMs)
    .filter((value): value is number => typeof value === 'number' && Number.isFinite(value));
  const warmDashboardReady = warm
    .filter((sample) => sample.journey === 'authenticated-dashboard')
    .map((sample) => sample.metrics.dataReadyMs)
    .filter((value): value is number => typeof value === 'number' && Number.isFinite(value));
  const warmNavigationReady = warm
    .filter((sample) => sample.journey === 'authenticated-navigation')
    .map((sample) => sample.metrics.dataReadyMs)
    .filter((value): value is number => typeof value === 'number' && Number.isFinite(value));
  return [
    budgetResult(
      'initial-visible-content',
      'Public landing first contentful paint',
      'fcpMs',
      1500,
      metricValues(visibleSamples, 'fcpMs'),
    ),
    budgetResult(
      'landing-lcp',
      'Public landing largest contentful paint',
      'lcpMs',
      2500,
      metricValues(visibleSamples, 'lcpMs'),
    ),
    budgetResult(
      'warm-api-p95',
      'Warm cohort API request duration',
      'apiRequestDurationMs',
      500,
      warmApiDurations,
    ),
    budgetResult(
      'warm-dashboard-data-ready',
      'Warm authenticated dashboard document load data ready',
      'dataReadyMs',
      2000,
      warmDashboardReady,
    ),
    budgetResult(
      'warm-navigation-data-ready',
      'Warm authenticated SPA navigation data ready',
      'dataReadyMs',
      2000,
      warmNavigationReady,
    ),
  ];
}

function availabilityFor(
  samples: readonly PerfSample[],
  metadata: ReportMetadata,
): PerfReport['availability'] {
  const publicSamples = samples.filter((sample) => sample.journey === 'public-landing');
  const authSamples = samples.filter((sample) => sample.journey !== 'public-landing');
  const publicLanding = publicSamples.length
    ? { status: 'measured' as const, reason: null }
    : { status: 'unavailable' as const, reason: 'No public landing samples were captured.' };
  return {
    publicLanding,
    authenticated: authenticatedAvailability(authSamples, metadata),
    telemetry: {
      status: metadata.telemetry.status,
      reason: metadata.telemetry.reason,
    },
  };
}

function authenticatedAvailability(
  authSamples: readonly PerfSample[],
  metadata: ReportMetadata,
): PerfReport['availability']['authenticated'] {
  if (!metadata.authEnabled) {
    return {
      status: 'not-configured',
      reason: metadata.authReason ?? 'PERF_AUTH_STORAGE_STATE was not configured.',
    };
  }
  if (authSamples.length > 0) return { status: 'measured', reason: null };
  return { status: 'unavailable', reason: 'Authenticated samples were not captured.' };
}

export function buildReport(
  metadata: ReportMetadata,
  rawSamples: readonly PerfSample[],
): PerfReport {
  const samples = [...rawSamples].sort(compareSampleOrder);
  const groups = groupSamples(samples);
  const browserVersions = [...new Set(samples.map((sample) => sample.browserVersion))].sort(
    (left, right) => left.localeCompare(right),
  );
  const availability = availabilityFor(samples, metadata);
  const limitations = [...DEFAULT_LIMITATIONS];
  if (availability.authenticated.status !== 'measured') {
    limitations.push(
      'Authenticated dashboard and navigation cohorts were not measured; only public landing metrics are available.',
    );
  }
  if (metadata.telemetry.status === 'unavailable') {
    limitations.push(
      `Backend/Cosmos telemetry was unavailable (${metadata.telemetry.reason ?? 'unknown'}); cold-start and RU conclusions are unverified.`,
    );
  }
  if (metadata.deploymentRevision === null) {
    limitations.push(
      'Deployment revision was not supplied; confirm the deployed revision before comparing runs.',
    );
  }
  if (samples.some((sample) => sample.cohort === 'idle-first') && metadata.idleWaitMs === 0) {
    limitations.push(
      'Idle-first cohort ran with a zero idle wait and does not represent an idle period.',
    );
  }
  if ((metadata.invalidSampleFiles ?? 0) > 0) {
    limitations.push(
      `${metadata.invalidSampleFiles} invalid sample file(s) were ignored while building the report.`,
    );
  }
  return {
    schemaVersion: 1,
    generatedAt: metadata.generatedAt ?? new Date().toISOString(),
    run: {
      id: metadata.runId,
      baseOrigin: metadata.baseOrigin,
      deploymentRevision: metadata.deploymentRevision,
      deploymentEnvironment: metadata.deploymentEnvironment,
      repetitions: metadata.repetitions,
      idleWaitMs: metadata.idleWaitMs,
      idleRepetitions: metadata.idleRepetitions,
      invalidSampleFiles: metadata.invalidSampleFiles ?? 0,
    },
    availability,
    environment: {
      browserVersions,
      viewport: '1280x800',
      network: 'unthrottled local Playwright browser; record location/network separately',
    },
    budgets: evaluateBudgets(samples),
    summary: {
      sampleCount: samples.length,
      groupCount: groups.length,
      groups,
    },
    samples,
    telemetry: metadata.telemetry,
    limitations,
  };
}

function formatValue(value: number | null): string {
  return value === null ? 'unavailable' : value.toFixed(1);
}

function metricCell(group: SummaryGroup, key: string): string {
  const stats = group.metrics[key];
  if (!stats || stats.count === 0) return 'unavailable';
  return `${formatValue(stats.median)} / ${formatValue(stats.p95)} (n=${stats.count})`;
}

function budgetStatus(met: boolean | null): string {
  if (met === null) return 'unavailable';
  return met ? 'met' : 'not met';
}

function codeValue(value: string | null): string {
  return value === null ? 'unavailable' : `\`${value}\``;
}

function budgetRow(budget: BudgetResult): string {
  const status = budgetStatus(budget.met);
  const observed =
    budget.observedMs === null ? 'unavailable' : `${budget.observedMs.toFixed(1)} ms`;
  const note = budget.note ? ` ${budget.note}` : '';
  return `| ${budget.id} | < ${budget.thresholdMs} ms | ${observed} | ${budget.sampleCount} | ${status}.${note} |`;
}

function markdownGroupRow(group: SummaryGroup): string {
  const small = group.smallSample ? ' (small)' : '';
  const cacheHit = group.cacheHitRate === null ? 'unavailable' : group.cacheHitRate.toFixed(1);
  return `| ${group.journey} | ${group.cohort} | ${group.sampleCount}${small} | ${metricCell(group, 'ttfbMs')} | ${metricCell(group, 'fcpMs')} | ${metricCell(group, 'lcpMs')} | ${metricCell(group, 'cls')} | ${metricCell(group, 'shellVisibleMs')} | ${metricCell(group, 'contentReadyMs')} | ${metricCell(group, 'dataReadyMs')} | ${formatValue(group.requestCount.median)} / ${formatValue(group.requestCount.p95)} | ${formatValue(group.transferBytes.median)} / ${formatValue(group.transferBytes.p95)} | ${formatValue(group.apiRequestDuration.median)} / ${formatValue(group.apiRequestDuration.p95)} | ${cacheHit} | ${group.errorSamples} |`;
}

function markdownTelemetryLines(report: PerfReport): string[] {
  const reasonSuffix = report.telemetry.reason ? ` (${report.telemetry.reason})` : '';
  const coldWorker = report.telemetry.coldStart.verifiedColdWorker;
  const revisionMatch = report.telemetry.deployment.matchesRun;
  return [
    `- Status: ${report.telemetry.status}${reasonSuffix}`,
    `- Spans: total=${report.telemetry.totalSpans}, matched=${report.telemetry.matchedSpans}, unmatched=${report.telemetry.unmatchedSpans}`,
    `- Cosmos: calls=${report.telemetry.cosmos.calls}, RU=${report.telemetry.cosmos.totalRequestCharge ?? 'unavailable'}, throttled=${report.telemetry.cosmos.throttled}, failures=${report.telemetry.cosmos.failures}`,
    `- Cold worker verified: ${coldWorker === null ? 'unavailable' : String(coldWorker)}`,
    `- Deployment revision match: ${revisionMatch === null ? 'unavailable' : String(revisionMatch)}`,
  ];
}

export function renderMarkdown(report: PerfReport): string {
  const browser = report.environment.browserVersions.length
    ? report.environment.browserVersions.join(', ')
    : 'unavailable';
  const lines = [
    '# MemoryWell deployed performance report',
    '',
    `- Run: \`${report.run.id}\``,
    `- Base origin: \`${report.run.baseOrigin}\``,
    `- Generated: ${report.generatedAt}`,
    `- Deployment revision: ${codeValue(report.run.deploymentRevision)}`,
    `- Environment: ${report.run.deploymentEnvironment ?? 'unavailable'}`,
    `- Repetitions: ${report.run.repetitions}; idle wait: ${report.run.idleWaitMs} ms`,
    `- Browser: ${browser}`,
    '',
    '## Availability',
    '',
    '| Area | Status | Detail |',
    '| --- | --- | --- |',
    `| Public landing | ${report.availability.publicLanding.status} | ${report.availability.publicLanding.reason ?? ''} |`,
    `| Authenticated journeys | ${report.availability.authenticated.status} | ${report.availability.authenticated.reason ?? ''} |`,
    `| Backend/Cosmos telemetry | ${report.availability.telemetry.status} | ${report.availability.telemetry.reason ?? ''} |`,
    '',
    '## Budgets',
    '',
    '| Budget | Target | Observed p95 | Samples | Status |',
    '| --- | --- | --- | --- | --- |',
    ...report.budgets.map(budgetRow),
    '',
    '## Summary by journey and cohort',
    '',
    'All metric cells are median / p95 (sample count). Missing values are explicit as unavailable.',
    '',
    '| Journey | Cohort | Samples | TTFB ms | FCP ms | LCP ms | CLS | Shell ms | Content ms | Data-ready ms | Requests | Bytes | API p50 / p95 | Cache hit % | Error samples |',
    '| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |',
    ...report.summary.groups.map(markdownGroupRow),
    '',
    '## Backend and Cosmos telemetry',
    '',
    ...markdownTelemetryLines(report),
    '',
    '## Limitations',
    '',
    ...report.limitations.map((limitation) => `- ${limitation}`),
    '',
  ];
  return lines.join('\n');
}

function escapeHtml(value: string): string {
  return value
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;')
    .replaceAll("'", '&#39;');
}

function htmlCells(tag: string, cells: readonly string[]): string {
  return cells.map((cell) => `<${tag}>${escapeHtml(cell)}</${tag}>`).join('');
}

function htmlTable(headers: readonly string[], rows: readonly (readonly string[])[]): string {
  const head = htmlCells('th', headers);
  const body = rows.map((row) => `<tr>${htmlCells('td', row)}</tr>`).join('\n');
  return `<table><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table>`;
}

export function renderHtml(report: PerfReport): string {
  const availabilityRows = [
    [
      'Public landing',
      report.availability.publicLanding.status,
      report.availability.publicLanding.reason ?? '',
    ],
    [
      'Authenticated journeys',
      report.availability.authenticated.status,
      report.availability.authenticated.reason ?? '',
    ],
    [
      'Backend/Cosmos telemetry',
      report.availability.telemetry.status,
      report.availability.telemetry.reason ?? '',
    ],
  ];
  const summaryRows = report.summary.groups.map((group) => [
    group.journey,
    `${group.cohort}${group.smallSample ? ' (small sample)' : ''}`,
    String(group.sampleCount),
    metricCell(group, 'ttfbMs'),
    metricCell(group, 'fcpMs'),
    metricCell(group, 'lcpMs'),
    metricCell(group, 'cls'),
    metricCell(group, 'shellVisibleMs'),
    metricCell(group, 'contentReadyMs'),
    metricCell(group, 'dataReadyMs'),
    `${formatValue(group.requestCount.median)} / ${formatValue(group.requestCount.p95)}`,
    `${formatValue(group.transferBytes.median)} / ${formatValue(group.transferBytes.p95)}`,
    `${formatValue(group.apiRequestDuration.median)} / ${formatValue(group.apiRequestDuration.p95)}`,
    group.cacheHitRate === null ? 'unavailable' : `${group.cacheHitRate.toFixed(1)}%`,
    String(group.errorSamples),
  ]);
  const budgetRows = report.budgets.map((budget) => [
    budget.id,
    `${budget.description} (< ${budget.thresholdMs} ms)`,
    budget.observedMs === null ? 'unavailable' : `${budget.observedMs.toFixed(1)} ms`,
    String(budget.sampleCount),
    budgetStatus(budget.met),
    budget.note ?? '',
  ]);
  const limitations = report.limitations.map((item) => `<li>${escapeHtml(item)}</li>`).join('\n');
  return `<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>MemoryWell performance report</title>
<style>
body{font-family:system-ui,-apple-system,sans-serif;margin:2rem auto;max-width:1200px;padding:0 1rem;color:#1f2933;line-height:1.45}
table{border-collapse:collapse;width:100%;margin:1rem 0;font-size:.85rem}
th,td{border:1px solid #cbd2d9;padding:.4rem .5rem;text-align:left;vertical-align:top}
th{background:#f0f4f8}
code{background:#f0f4f8;padding:.1rem .25rem}
</style>
</head>
<body>
<h1>MemoryWell deployed performance report</h1>
<p>Run <code>${escapeHtml(report.run.id)}</code> against <code>${escapeHtml(report.run.baseOrigin)}</code> at ${escapeHtml(report.generatedAt)}.</p>
<p>Deployment revision: <code>${escapeHtml(report.run.deploymentRevision ?? 'unavailable')}</code>; environment: <code>${escapeHtml(report.run.deploymentEnvironment ?? 'unavailable')}</code>; repetitions: ${report.run.repetitions}; idle wait: ${report.run.idleWaitMs} ms.</p>
<p><a href="report.json">Machine-readable report JSON</a> · <a href="summary.md">Markdown summary</a></p>
<h2>Availability</h2>
${htmlTable(['Area', 'Status', 'Detail'], availabilityRows)}
<h2>Budgets</h2>
${htmlTable(['Budget', 'Description', 'Observed p95', 'Samples', 'Status', 'Note'], budgetRows)}
<h2>Summary by journey and cohort</h2>
<p>Metric cells are median / p95 (sample count); missing values are explicit as unavailable.</p>
${htmlTable(
  [
    'Journey',
    'Cohort',
    'Samples',
    'TTFB',
    'FCP',
    'LCP',
    'CLS',
    'Shell',
    'Content',
    'Data-ready',
    'Requests',
    'Bytes',
    'API p50 / p95',
    'Cache hit',
    'Error samples',
  ],
  summaryRows,
)}
<h2>Backend and Cosmos telemetry</h2>
<ul>
<li>Status: ${escapeHtml(report.telemetry.status)}${report.telemetry.reason ? ` (${escapeHtml(report.telemetry.reason)})` : ''}</li>
<li>Spans: total ${report.telemetry.totalSpans}, matched ${report.telemetry.matchedSpans}, unmatched ${report.telemetry.unmatchedSpans}</li>
<li>Cosmos: calls ${report.telemetry.cosmos.calls}, RU ${escapeHtml(report.telemetry.cosmos.totalRequestCharge === null ? 'unavailable' : String(report.telemetry.cosmos.totalRequestCharge))}, throttled ${report.telemetry.cosmos.throttled}, failures ${report.telemetry.cosmos.failures}</li>
<li>Cold worker verified: ${escapeHtml(report.telemetry.coldStart.verifiedColdWorker === null ? 'unavailable' : String(report.telemetry.coldStart.verifiedColdWorker))}</li>
</ul>
<h2>Limitations</h2>
<ul>
${limitations}
</ul>
</body>
</html>
`;
}

export function writeReports(
  report: PerfReport,
  outputDir: string,
): { jsonPath: string; markdownPath: string; htmlPath: string } {
  mkdirSync(outputDir, { recursive: true });
  const jsonPath = join(outputDir, 'report.json');
  const markdownPath = join(outputDir, 'summary.md');
  const htmlPath = join(outputDir, 'index.html');
  writeFileSync(jsonPath, `${JSON.stringify(report, null, 2)}\n`, 'utf8');
  writeFileSync(markdownPath, renderMarkdown(report), 'utf8');
  writeFileSync(htmlPath, renderHtml(report), 'utf8');
  return { jsonPath, markdownPath, htmlPath };
}
