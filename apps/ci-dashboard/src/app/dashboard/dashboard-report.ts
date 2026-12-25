/**
 * Versioned public CI dashboard report contract.
 *
 * The report is a bounded, sanitized public projection of the trusted
 * `ci-workflow-report` artifact. Raw logs, commands, paths and diagnostics stay
 * in the source artifacts; this contract only carries allowlisted metadata.
 */

export const DASHBOARD_SCHEMA_VERSION = 1;
export const DASHBOARD_KIND = 'ci-dashboard-report';

export const DASHBOARD_CHECK_STATUSES = [
  'success',
  'failure',
  'cancelled',
  'skipped',
  'not-run',
  'not-applicable',
  'blocked',
  'unavailable',
  'unknown',
] as const;
export type DashboardCheckStatus = (typeof DASHBOARD_CHECK_STATUSES)[number];

export const DASHBOARD_LINK_KINDS = [
  'run',
  'job',
  'artifact',
  'cloud',
  'report',
  'docs',
  'check',
  'pages',
] as const;
export type DashboardLinkKind = (typeof DASHBOARD_LINK_KINDS)[number];

export interface DashboardRun {
  id: number | null;
  attempt: number;
  url: string;
  event: string;
  workflow: string;
  status: string;
  conclusion: string;
  title: string;
  elapsedSeconds: number | null;
}

export interface DashboardCandidate {
  sha: string;
  ref: string;
  baseRef: string;
  baseSha: string;
  pullRequest: number | null;
}

export interface DashboardScopeSide {
  mode: string;
  base: string;
  head: string;
  reason: string;
  status: string;
  planStatus: string;
  targets: string[];
  taskCount: number | null;
  affectedProjects: string[];
  affectedProjectCount: number | null;
  affectedProjectsKnown: boolean;
  affectedProjectsTruncated: boolean;
  e2eWebStatus: string | null;
  e2eBffStatus: string | null;
}

export interface DashboardScopeOverlap {
  available: boolean;
  overlapProjectCount: number | null;
  cumulativeOnlyProjectCount: number | null;
  cumulativeOnlyProjects: string[];
}

export interface DashboardScope {
  mode: string;
  reason: string;
  validationMode: string;
  validationReason: string;
  base: string;
  head: string;
  incrementalBase: string;
  cumulativeBase: string;
  incremental: DashboardScopeSide;
  cumulative: DashboardScopeSide;
  overlap: DashboardScopeOverlap;
}

export interface DashboardGateResult {
  job: string;
  result: string;
  status: string;
  required: boolean;
  reason: string | null;
}

export interface DashboardGate {
  status: string;
  authoritative: boolean;
  required: boolean;
  failedJobs: string[];
  results: DashboardGateResult[];
}

export interface DashboardCheck {
  id: string;
  label: string;
  producer: string;
  required: boolean;
  status: DashboardCheckStatus;
  reason: string | null;
  durationSeconds: number | null;
}

export interface DashboardDashboardLink {
  label: string;
  url: string;
  kind: DashboardLinkKind;
}

export interface DashboardDiagnostic {
  severity: 'error' | 'warning' | 'info';
  code: string;
  message: string;
  checkId: string | null;
  url: string | null;
}

export interface DashboardNxSummary {
  total: number | null;
  passed: number | null;
  failed: number | null;
  skipped: number | null;
  cancelled: number | null;
  unknown: number | null;
  localCacheHits: number | null;
  remoteCacheHits: number | null;
  cacheMisses: number | null;
  nonCacheable: number | null;
  unknownCache: number | null;
  cacheableObserved: number | null;
  cacheHitRatePercent: number | null;
  cacheHitRateDenominator: string;
  tasksAvailable: boolean;
  tasksTruncated: boolean;
  incompatibleData: boolean;
  availableInvocations: number;
  unavailableInvocations: number;
  incompleteInvocations: number;
}

export interface DashboardNxTask {
  id: string;
  project: string;
  target: string;
  status: string;
  cache: string;
  durationSeconds: number | null;
}

export interface DashboardNxInvocation {
  id: string;
  mode: string;
  scope: string;
  durationSeconds: number | null;
  exitCode: number | null;
  available: boolean;
  metadataComplete: boolean;
  unavailableReason: string | null;
  summary: DashboardNxSummary;
  tasks: DashboardNxTask[];
}

export interface DashboardBreakdown {
  name: string;
  tasks: number;
  failed: number;
  cacheHits: number;
  cacheMisses: number;
}

export interface DashboardNx {
  status: string;
  reason: string | null;
  executionMode: string;
  executionReason: string;
  cloud: {
    state: string;
    reason: string;
    runUrl: string;
  };
  aggregate: DashboardNxSummary;
  invocations: DashboardNxInvocation[];
  slowestTasks: DashboardNxTask[];
  failedTasks: DashboardNxTask[];
  byProject: DashboardBreakdown[];
  byTarget: DashboardBreakdown[];
  timeline: {
    status: string;
    reason: string | null;
    spanSeconds: number | null;
    peakConcurrency: number | null;
    summedTaskSeconds: number | null;
    unaccountedWallSeconds: number | null;
  };
  criticalPath: {
    status: string;
    reason: string | null;
    durationSeconds: number | null;
    basis: string;
    path: string[];
  };
  resourceUsage: {
    status: string;
    mode: string;
    reason: string | null;
    source: string;
    sampleCount: number | null;
  };
  workers: {
    requested: number | null;
    started: number | null;
    stopReason: string;
  };
  credits: {
    measured: number | null;
    estimateCredits: number | null;
    estimateKind: string | null;
    reason: string | null;
  };
}

export interface DashboardTestProjectCount {
  project: string;
  status: string;
  total: number | null;
  passed: number | null;
  failed: number | null;
  skipped: number | null;
}

export interface DashboardTestRecord {
  id: string;
  label: string;
  platform: string;
  producer: string;
  status: string;
  total: number | null;
  passed: number | null;
  failed: number | null;
  skipped: number | null;
  reason: string | null;
  projects?: DashboardTestProjectCount[];
}

export interface DashboardCoverageTotals {
  linePercent: number | null;
  branchPercent: number | null;
  linesCovered: number | null;
  linesTotal: number | null;
  branchesCovered: number | null;
  branchesTotal: number | null;
}

export interface DashboardCoverageReport extends DashboardCoverageTotals {
  name: string;
}

export interface DashboardCoverageGroup {
  id: string;
  label: string;
  status: string;
  source: string;
  totals: DashboardCoverageTotals | null;
  reports: DashboardCoverageReport[];
  reason: string | null;
}

export interface DashboardCoverage {
  status: string;
  reason: string | null;
  groups: DashboardCoverageGroup[];
}

export interface DashboardSonar {
  status: string;
  gateStatus: string;
  analysisId: string;
  projectKey: string;
  reason: string | null;
  dashboardUrl: string;
}

export interface DashboardVisualCounts {
  changed: number;
  new: number;
  removed: number;
  unchanged: number;
}

export interface DashboardRunProvenance {
  runId: number | null;
  runUrl: string;
  commit: string;
  branch: string;
  pullRequest: number | null;
  capturedAt: string | null;
  status: string | null;
  scope: string | null;
}

export interface DashboardVisual {
  status: string;
  scope: string;
  reason: string | null;
  baseline: {
    status: string;
    label: string;
    reason: string | null;
    provenance: DashboardRunProvenance | null;
  };
  capture: {
    status: string;
    scope: string;
    complete: boolean | null;
  };
  comparison: {
    status: string;
    complete: boolean | null;
    comparable: boolean | null;
    reason: string | null;
    counts: DashboardVisualCounts | null;
  };
  counts: DashboardVisualCounts | null;
}

export interface DashboardTimingJob {
  id: number | null;
  name: string;
  conclusion: string;
  durationSeconds: number | null;
  url: string;
}

export interface DashboardTimings {
  status: string;
  elapsedSeconds: number | null;
  completedJobSeconds: number | null;
  reason: string | null;
  jobs: DashboardTimingJob[];
}

export interface DashboardProducer {
  producer: string;
  label: string;
  status: string;
}

export interface DashboardReport {
  schemaVersion: typeof DASHBOARD_SCHEMA_VERSION;
  kind: typeof DASHBOARD_KIND;
  generatedAt: string;
  repository: string;
  status: string;
  reportingStatus: string;
  noAffected: boolean | null;
  run: DashboardRun;
  candidate: DashboardCandidate;
  scope: DashboardScope;
  gate: DashboardGate;
  checks: DashboardCheck[];
  nx: DashboardNx;
  tests: DashboardTestRecord[];
  coverage: DashboardCoverage;
  sonar: DashboardSonar;
  visual: DashboardVisual;
  timings: DashboardTimings;
  diagnostics: DashboardDiagnostic[];
  links: DashboardDashboardLink[];
  producers: DashboardProducer[];
}

export interface DashboardValidationResult {
  valid: boolean;
  errors: string[];
  report: DashboardReport | null;
}

function hasControlChars(value: string): boolean {
  for (let index = 0; index < value.length; index += 1) {
    const code = value.codePointAt(index);
    if (code === undefined) continue;
    if (code < 0x20 || code === 0x7f) return true;
  }
  return false;
}
const MAX_ITEMS = 200;

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function isBoundedString(value: unknown, max = 500, allowEmpty = false): value is string {
  return (
    typeof value === 'string' &&
    value.length <= max &&
    !hasControlChars(value) &&
    (allowEmpty || value.trim().length > 0)
  );
}

function isOptionalUrl(value: unknown): value is string {
  if (value === '') return true;
  return isSafeHttpUrl(value);
}

function isSafeHttpUrl(value: unknown): value is string {
  if (typeof value !== 'string' || value.length > 2000 || hasControlChars(value)) {
    return false;
  }
  try {
    const url = new URL(value);
    return (url.protocol === 'https:' || url.protocol === 'http:') && url.hostname.length > 0;
  } catch {
    return false;
  }
}

function isNullableString(value: unknown, max = 1000): value is string | null {
  return value === null || isBoundedString(value, max, true);
}

function isNullableNumber(value: unknown): value is number | null {
  return value === null || (typeof value === 'number' && Number.isFinite(value) && value >= 0);
}

function isCountOrNull(value: unknown): value is number | null {
  return value === null || (typeof value === 'number' && Number.isInteger(value) && value >= 0);
}

function isStringArray(value: unknown, maxItems = MAX_ITEMS, maxChars = 200): value is string[] {
  return (
    Array.isArray(value) &&
    value.length <= maxItems &&
    value.every((item) => isBoundedString(item, maxChars))
  );
}

function isIsoTimestamp(value: unknown): value is string {
  return typeof value === 'string' && value.length <= 64 && !Number.isNaN(Date.parse(value));
}

function requireKeys(
  value: Record<string, unknown>,
  keys: readonly string[],
  prefix: string,
  errors: string[],
): boolean {
  let valid = true;
  for (const key of keys) {
    if (!(key in value)) {
      errors.push(`${prefix}.${key} is required`);
      valid = false;
    }
  }
  return valid;
}

function checkString(
  value: unknown,
  path: string,
  errors: string[],
  max = 500,
  allowEmpty = false,
): void {
  if (!isBoundedString(value, max, allowEmpty)) {
    errors.push(`${path} must be a bounded string`);
  }
}

function checkNullableString(value: unknown, path: string, errors: string[], max = 1000): void {
  if (!isNullableString(value, max)) errors.push(`${path} must be a bounded string or null`);
}

function checkUrl(value: unknown, path: string, errors: string[], allowEmpty = false): void {
  const valid = allowEmpty ? isOptionalUrl(value) : isSafeHttpUrl(value);
  if (!valid) errors.push(`${path} must be an http(s) URL`);
}

function validateScopeSide(value: unknown, path: string, errors: string[]): DashboardScopeSide {
  const fallback: DashboardScopeSide = {
    mode: 'unknown',
    base: '',
    head: '',
    reason: '',
    status: 'unknown',
    planStatus: 'unknown',
    targets: [],
    taskCount: null,
    affectedProjects: [],
    affectedProjectCount: null,
    affectedProjectsKnown: false,
    affectedProjectsTruncated: false,
    e2eWebStatus: null,
    e2eBffStatus: null,
  };
  if (!isRecord(value)) {
    errors.push(`${path} must be an object`);
    return fallback;
  }
  const required = [
    'mode',
    'base',
    'head',
    'reason',
    'status',
    'planStatus',
    'targets',
    'taskCount',
    'affectedProjects',
    'affectedProjectCount',
    'affectedProjectsKnown',
    'affectedProjectsTruncated',
    'e2eWebStatus',
    'e2eBffStatus',
  ] as const;
  if (!requireKeys(value, required, path, errors)) return fallback;
  for (const key of ['mode', 'base', 'head', 'reason', 'status', 'planStatus'] as const) {
    checkString(
      value[key],
      `${path}.${key}`,
      errors,
      200,
      key === 'base' || key === 'head' || key === 'reason',
    );
  }
  if (!isStringArray(value['targets'], 50, 100))
    errors.push(`${path}.targets must be a bounded string list`);
  if (!isStringArray(value['affectedProjects'], MAX_ITEMS, 200)) {
    errors.push(`${path}.affectedProjects must be a bounded string list`);
  }
  if (!isCountOrNull(value['taskCount']))
    errors.push(`${path}.taskCount must be a non-negative integer or null`);
  if (!isCountOrNull(value['affectedProjectCount'])) {
    errors.push(`${path}.affectedProjectCount must be a non-negative integer or null`);
  }
  for (const key of ['affectedProjectsKnown', 'affectedProjectsTruncated'] as const) {
    if (typeof value[key] !== 'boolean') errors.push(`${path}.${key} must be boolean`);
  }
  checkNullableString(value['e2eWebStatus'], `${path}.e2eWebStatus`, errors, 100);
  checkNullableString(value['e2eBffStatus'], `${path}.e2eBffStatus`, errors, 100);
  return value as unknown as DashboardScopeSide;
}

function validateScope(value: unknown, errors: string[]): DashboardScope {
  if (!isRecord(value)) {
    errors.push('scope must be an object');
    return {} as DashboardScope;
  }
  requireKeys(
    value,
    [
      'mode',
      'reason',
      'validationMode',
      'validationReason',
      'base',
      'head',
      'incrementalBase',
      'cumulativeBase',
      'incremental',
      'cumulative',
      'overlap',
    ],
    'scope',
    errors,
  );
  for (const key of [
    'mode',
    'reason',
    'validationMode',
    'validationReason',
    'base',
    'head',
    'incrementalBase',
    'cumulativeBase',
  ]) {
    checkString(
      value[key],
      `scope.${key}`,
      errors,
      200,
      ['base', 'head', 'incrementalBase', 'cumulativeBase'].includes(key),
    );
  }
  validateScopeSide(value['incremental'], 'scope.incremental', errors);
  validateScopeSide(value['cumulative'], 'scope.cumulative', errors);
  const overlap = value['overlap'];
  if (!isRecord(overlap)) {
    errors.push('scope.overlap must be an object');
  } else {
    requireKeys(
      overlap,
      ['available', 'overlapProjectCount', 'cumulativeOnlyProjectCount', 'cumulativeOnlyProjects'],
      'scope.overlap',
      errors,
    );
    if (typeof overlap['available'] !== 'boolean')
      errors.push('scope.overlap.available must be boolean');
    if (!isCountOrNull(overlap['overlapProjectCount']))
      errors.push('scope.overlap.overlapProjectCount must be a non-negative integer or null');
    if (!isCountOrNull(overlap['cumulativeOnlyProjectCount']))
      errors.push(
        'scope.overlap.cumulativeOnlyProjectCount must be a non-negative integer or null',
      );
    if (!isStringArray(overlap['cumulativeOnlyProjects'], MAX_ITEMS, 200)) {
      errors.push('scope.overlap.cumulativeOnlyProjects must be a bounded string list');
    }
  }
  return value as unknown as DashboardScope;
}

function validateGate(value: unknown, errors: string[]): void {
  if (!isRecord(value)) {
    errors.push('gate must be an object');
    return;
  }
  requireKeys(
    value,
    ['status', 'authoritative', 'required', 'failedJobs', 'results'],
    'gate',
    errors,
  );
  checkString(value['status'], 'gate.status', errors, 100);
  if (typeof value['authoritative'] !== 'boolean')
    errors.push('gate.authoritative must be boolean');
  if (typeof value['required'] !== 'boolean') errors.push('gate.required must be boolean');
  if (!isStringArray(value['failedJobs'], 50, 100))
    errors.push('gate.failedJobs must be a bounded string list');
  if (!Array.isArray(value['results']) || value['results'].length > MAX_ITEMS) {
    errors.push('gate.results must be a bounded array');
    return;
  }
  value['results'].forEach((item, index) => {
    if (!isRecord(item)) {
      errors.push(`gate.results[${index}] must be an object`);
      return;
    }
    requireKeys(
      item,
      ['job', 'result', 'status', 'required', 'reason'],
      `gate.results[${index}]`,
      errors,
    );
    checkString(item['job'], `gate.results[${index}].job`, errors, 100);
    checkString(item['result'], `gate.results[${index}].result`, errors, 100);
    checkString(item['status'], `gate.results[${index}].status`, errors, 100);
    if (typeof item['required'] !== 'boolean')
      errors.push(`gate.results[${index}].required must be boolean`);
    checkNullableString(item['reason'], `gate.results[${index}].reason`, errors, 500);
  });
}

function validateChecks(value: unknown, errors: string[]): void {
  if (!Array.isArray(value) || value.length > MAX_ITEMS * 2) {
    errors.push('checks must be a bounded array');
    return;
  }
  value.forEach((item, index) => {
    const prefix = `checks[${index}]`;
    if (!isRecord(item)) {
      errors.push(`${prefix} must be an object`);
      return;
    }
    requireKeys(
      item,
      ['id', 'label', 'producer', 'required', 'status', 'reason', 'durationSeconds'],
      prefix,
      errors,
    );
    for (const key of ['id', 'label', 'producer'] as const)
      checkString(item[key], `${prefix}.${key}`, errors, 200);
    if (typeof item['required'] !== 'boolean') errors.push(`${prefix}.required must be boolean`);
    if (
      typeof item['status'] !== 'string' ||
      !(DASHBOARD_CHECK_STATUSES as readonly string[]).includes(item['status'])
    ) {
      errors.push(`${prefix}.status is not a supported status`);
    }
    checkNullableString(item['reason'], `${prefix}.reason`, errors, 500);
    if (!isNullableNumber(item['durationSeconds']))
      errors.push(`${prefix}.durationSeconds must be a non-negative number or null`);
  });
}

function validateNxSummary(value: unknown, prefix: string, errors: string[]): void {
  if (!isRecord(value)) {
    errors.push(`${prefix} must be an object`);
    return;
  }
  const counts = [
    'total',
    'passed',
    'failed',
    'skipped',
    'cancelled',
    'unknown',
    'localCacheHits',
    'remoteCacheHits',
    'cacheMisses',
    'nonCacheable',
    'unknownCache',
    'cacheableObserved',
    'availableInvocations',
    'unavailableInvocations',
    'incompleteInvocations',
  ] as const;
  for (const key of counts) {
    if (!isCountOrNull(value[key]))
      errors.push(`${prefix}.${key} must be a non-negative integer or null`);
  }
  if (!isNullableNumber(value['cacheHitRatePercent'])) {
    errors.push(`${prefix}.cacheHitRatePercent must be a non-negative number or null`);
  }
  checkString(
    value['cacheHitRateDenominator'],
    `${prefix}.cacheHitRateDenominator`,
    errors,
    300,
    true,
  );
  for (const key of ['tasksAvailable', 'tasksTruncated', 'incompatibleData'] as const) {
    if (typeof value[key] !== 'boolean') errors.push(`${prefix}.${key} must be boolean`);
  }
}

function validateTask(item: unknown, prefix: string, errors: string[]): void {
  if (!isRecord(item)) {
    errors.push(`${prefix} must be an object`);
    return;
  }
  requireKeys(
    item,
    ['id', 'project', 'target', 'status', 'cache', 'durationSeconds'],
    prefix,
    errors,
  );
  for (const key of ['id', 'project', 'target', 'status', 'cache'] as const) {
    checkString(item[key], `${prefix}.${key}`, errors, 300);
  }
  if (!isNullableNumber(item['durationSeconds']))
    errors.push(`${prefix}.durationSeconds must be a non-negative number or null`);
}

function validateTaskList(value: unknown, prefix: string, errors: string[], maxItems = 100): void {
  if (!Array.isArray(value) || value.length > maxItems) {
    errors.push(`${prefix} must be a bounded array`);
    return;
  }
  value.forEach((item, index) => validateTask(item, `${prefix}[${index}]`, errors));
}

function validateBreakdown(value: unknown, prefix: string, errors: string[]): void {
  if (!Array.isArray(value) || value.length > 100) {
    errors.push(`${prefix} must be a bounded array`);
    return;
  }
  value.forEach((item, index) => {
    const path = `${prefix}[${index}]`;
    if (!isRecord(item)) {
      errors.push(`${path} must be an object`);
      return;
    }
    requireKeys(item, ['name', 'tasks', 'failed', 'cacheHits', 'cacheMisses'], path, errors);
    checkString(item['name'], `${path}.name`, errors, 200);
    for (const key of ['tasks', 'failed', 'cacheHits', 'cacheMisses'] as const) {
      if (!isCountOrNull(item[key]))
        errors.push(`${path}.${key} must be a non-negative integer or null`);
    }
  });
}

function validateNxCloud(value: unknown, errors: string[]): void {
  if (!isRecord(value)) {
    errors.push('nx.cloud must be an object');
    return;
  }
  requireKeys(value, ['state', 'reason', 'runUrl'], 'nx.cloud', errors);
  checkString(value['state'], 'nx.cloud.state', errors, 100);
  checkString(value['reason'], 'nx.cloud.reason', errors, 500, true);
  checkUrl(value['runUrl'], 'nx.cloud.runUrl', errors, true);
}

function validateNxInvocation(item: unknown, index: number, errors: string[]): void {
  const prefix = `nx.invocations[${index}]`;
  if (!isRecord(item)) {
    errors.push(`${prefix} must be an object`);
    return;
  }
  requireKeys(
    item,
    [
      'id',
      'mode',
      'scope',
      'durationSeconds',
      'exitCode',
      'available',
      'metadataComplete',
      'unavailableReason',
      'summary',
      'tasks',
    ],
    prefix,
    errors,
  );
  for (const key of ['id', 'mode', 'scope']) {
    checkString(item[key], `${prefix}.${key}`, errors, 200);
  }
  if (!isNullableNumber(item['durationSeconds']))
    errors.push(`${prefix}.durationSeconds must be a non-negative number or null`);
  if (!isCountOrNull(item['exitCode']))
    errors.push(`${prefix}.exitCode must be a non-negative integer or null`);
  if (typeof item['available'] !== 'boolean') errors.push(`${prefix}.available must be boolean`);
  if (typeof item['metadataComplete'] !== 'boolean') {
    errors.push(`${prefix}.metadataComplete must be boolean`);
  }
  checkNullableString(item['unavailableReason'], `${prefix}.unavailableReason`, errors, 500);
  validateNxSummary(item['summary'], `${prefix}.summary`, errors);
  validateTaskList(item['tasks'], `${prefix}.tasks`, errors);
}

function validateNxInvocations(value: unknown, errors: string[]): void {
  if (!Array.isArray(value) || value.length > 20) {
    errors.push('nx.invocations must be a bounded array');
    return;
  }
  value.forEach((item, index) => validateNxInvocation(item, index, errors));
}

function validateNxTimeline(value: unknown, errors: string[]): void {
  if (!isRecord(value)) {
    errors.push('nx.timeline must be an object');
    return;
  }
  requireKeys(
    value,
    [
      'status',
      'reason',
      'spanSeconds',
      'peakConcurrency',
      'summedTaskSeconds',
      'unaccountedWallSeconds',
    ],
    'nx.timeline',
    errors,
  );
  checkString(value['status'], 'nx.timeline.status', errors, 100);
  checkNullableString(value['reason'], 'nx.timeline.reason', errors, 500);
  for (const key of [
    'spanSeconds',
    'peakConcurrency',
    'summedTaskSeconds',
    'unaccountedWallSeconds',
  ]) {
    if (!isNullableNumber(value[key])) {
      errors.push(`nx.timeline.${key} must be a non-negative number or null`);
    }
  }
}

function validateNxCriticalPath(value: unknown, errors: string[]): void {
  if (!isRecord(value)) {
    errors.push('nx.criticalPath must be an object');
    return;
  }
  requireKeys(
    value,
    ['status', 'reason', 'durationSeconds', 'basis', 'path'],
    'nx.criticalPath',
    errors,
  );
  checkString(value['status'], 'nx.criticalPath.status', errors, 100);
  checkNullableString(value['reason'], 'nx.criticalPath.reason', errors, 500);
  if (!isNullableNumber(value['durationSeconds'])) {
    errors.push('nx.criticalPath.durationSeconds must be a non-negative number or null');
  }
  checkString(value['basis'], 'nx.criticalPath.basis', errors, 100, true);
  if (!isStringArray(value['path'], 50, 300)) {
    errors.push('nx.criticalPath.path must be a bounded string list');
  }
}

function validateNxResourceUsage(value: unknown, errors: string[]): void {
  if (!isRecord(value)) {
    errors.push('nx.resourceUsage must be an object');
    return;
  }
  requireKeys(
    value,
    ['status', 'mode', 'reason', 'source', 'sampleCount'],
    'nx.resourceUsage',
    errors,
  );
  for (const key of ['status', 'mode', 'source']) {
    checkString(value[key], `nx.resourceUsage.${key}`, errors, 200, key === 'source');
  }
  checkNullableString(value['reason'], 'nx.resourceUsage.reason', errors, 500);
  if (!isCountOrNull(value['sampleCount'])) {
    errors.push('nx.resourceUsage.sampleCount must be a non-negative integer or null');
  }
}

function validateNxWorkers(value: unknown, errors: string[]): void {
  if (!isRecord(value)) {
    errors.push('nx.workers must be an object');
    return;
  }
  requireKeys(value, ['requested', 'started', 'stopReason'], 'nx.workers', errors);
  if (!isCountOrNull(value['requested'])) {
    errors.push('nx.workers.requested must be a non-negative integer or null');
  }
  if (!isCountOrNull(value['started'])) {
    errors.push('nx.workers.started must be a non-negative integer or null');
  }
  checkString(value['stopReason'], 'nx.workers.stopReason', errors, 200, true);
}

function validateNxCredits(value: unknown, errors: string[]): void {
  if (!isRecord(value)) {
    errors.push('nx.credits must be an object');
    return;
  }
  requireKeys(
    value,
    ['measured', 'estimateCredits', 'estimateKind', 'reason'],
    'nx.credits',
    errors,
  );
  if (!isNullableNumber(value['measured'])) {
    errors.push('nx.credits.measured must be a non-negative number or null');
  }
  if (!isNullableNumber(value['estimateCredits'])) {
    errors.push('nx.credits.estimateCredits must be a non-negative number or null');
  }
  checkNullableString(value['estimateKind'], 'nx.credits.estimateKind', errors, 100);
  checkNullableString(value['reason'], 'nx.credits.reason', errors, 500);
}

function validateNx(value: unknown, errors: string[]): void {
  if (!isRecord(value)) {
    errors.push('nx must be an object');
    return;
  }
  requireKeys(
    value,
    [
      'status',
      'reason',
      'executionMode',
      'executionReason',
      'cloud',
      'aggregate',
      'invocations',
      'slowestTasks',
      'failedTasks',
      'byProject',
      'byTarget',
      'timeline',
      'criticalPath',
      'resourceUsage',
      'workers',
      'credits',
    ],
    'nx',
    errors,
  );
  for (const key of ['status', 'executionMode', 'executionReason']) {
    checkString(value[key], `nx.${key}`, errors, 300);
  }
  checkNullableString(value['reason'], 'nx.reason', errors, 1000);
  validateNxCloud(value['cloud'], errors);
  validateNxSummary(value['aggregate'], 'nx.aggregate', errors);
  validateNxInvocations(value['invocations'], errors);
  validateTaskList(value['slowestTasks'], 'nx.slowestTasks', errors, 10);
  validateTaskList(value['failedTasks'], 'nx.failedTasks', errors, 50);
  validateBreakdown(value['byProject'], 'nx.byProject', errors);
  validateBreakdown(value['byTarget'], 'nx.byTarget', errors);
  validateNxTimeline(value['timeline'], errors);
  validateNxCriticalPath(value['criticalPath'], errors);
  validateNxResourceUsage(value['resourceUsage'], errors);
  validateNxWorkers(value['workers'], errors);
  validateNxCredits(value['credits'], errors);
}

function validateTests(value: unknown, errors: string[]): void {
  if (!Array.isArray(value) || value.length > 50) {
    errors.push('tests must be a bounded array');
    return;
  }
  value.forEach((item, index) => {
    const prefix = `tests[${index}]`;
    if (!isRecord(item)) {
      errors.push(`${prefix} must be an object`);
      return;
    }
    requireKeys(
      item,
      [
        'id',
        'label',
        'platform',
        'producer',
        'status',
        'total',
        'passed',
        'failed',
        'skipped',
        'reason',
      ],
      prefix,
      errors,
    );
    for (const key of ['id', 'label', 'platform', 'producer', 'status'] as const)
      checkString(item[key], `${prefix}.${key}`, errors, 200);
    for (const key of ['total', 'passed', 'failed', 'skipped'] as const) {
      if (!isCountOrNull(item[key]))
        errors.push(`${prefix}.${key} must be a non-negative integer or null`);
    }
    checkNullableString(item['reason'], `${prefix}.reason`, errors, 500);
    if (item['projects'] !== undefined) {
      validateTestProjects(item['projects'], `${prefix}.projects`, errors);
    }
  });
}

function validateTestProjects(value: unknown, prefix: string, errors: string[]): void {
  if (!Array.isArray(value) || value.length > 50) {
    errors.push(`${prefix} must be a bounded array`);
    return;
  }
  value.forEach((item, index) => {
    const itemPrefix = `${prefix}[${index}]`;
    if (!isRecord(item)) {
      errors.push(`${itemPrefix} must be an object`);
      return;
    }
    requireKeys(
      item,
      ['project', 'status', 'total', 'passed', 'failed', 'skipped'],
      itemPrefix,
      errors,
    );
    checkString(item['project'], `${itemPrefix}.project`, errors, 100);
    checkString(item['status'], `${itemPrefix}.status`, errors, 50);
    for (const key of ['total', 'passed', 'failed', 'skipped'] as const) {
      if (!isCountOrNull(item[key]))
        errors.push(`${itemPrefix}.${key} must be a non-negative integer or null`);
    }
  });
}

function validateCoverageTotals(value: unknown, prefix: string, errors: string[]): void {
  if (value === null) return;
  if (!isRecord(value)) {
    errors.push(`${prefix} must be an object or null`);
    return;
  }
  for (const key of ['linePercent', 'branchPercent'] as const) {
    if (!isNullableNumber(value[key]))
      errors.push(`${prefix}.${key} must be a non-negative number or null`);
  }
  for (const key of ['linesCovered', 'linesTotal', 'branchesCovered', 'branchesTotal'] as const) {
    if (!isCountOrNull(value[key]))
      errors.push(`${prefix}.${key} must be a non-negative integer or null`);
  }
}

function validateCoverage(value: unknown, errors: string[]): void {
  if (!isRecord(value)) {
    errors.push('coverage must be an object');
    return;
  }
  requireKeys(value, ['status', 'reason', 'groups'], 'coverage', errors);
  checkString(value['status'], 'coverage.status', errors, 100);
  checkNullableString(value['reason'], 'coverage.reason', errors, 500);
  if (!Array.isArray(value['groups']) || value['groups'].length > 50) {
    errors.push('coverage.groups must be a bounded array');
    return;
  }
  value['groups'].forEach((group, index) => {
    const prefix = `coverage.groups[${index}]`;
    if (!isRecord(group)) {
      errors.push(`${prefix} must be an object`);
      return;
    }
    requireKeys(
      group,
      ['id', 'label', 'status', 'source', 'totals', 'reports', 'reason'],
      prefix,
      errors,
    );
    for (const key of ['id', 'label', 'status', 'source'])
      checkString(group[key], `${prefix}.${key}`, errors, 200, key === 'source');
    checkNullableString(group['reason'], `${prefix}.reason`, errors, 500);
    validateCoverageTotals(group['totals'], `${prefix}.totals`, errors);
    if (!Array.isArray(group['reports']) || group['reports'].length > 100) {
      errors.push(`${prefix}.reports must be a bounded array`);
      return;
    }
    group['reports'].forEach((report, reportIndex) => {
      const reportPath = `${prefix}.reports[${reportIndex}]`;
      if (!isRecord(report)) {
        errors.push(`${reportPath} must be an object`);
        return;
      }
      checkString(report['name'], `${reportPath}.name`, errors, 300);
      validateCoverageTotals(report, reportPath, errors);
    });
  });
}

function validateSonar(value: unknown, errors: string[]): void {
  if (!isRecord(value)) {
    errors.push('sonar must be an object');
    return;
  }
  requireKeys(
    value,
    ['status', 'gateStatus', 'analysisId', 'projectKey', 'reason', 'dashboardUrl'],
    'sonar',
    errors,
  );
  for (const key of ['status', 'gateStatus', 'analysisId', 'projectKey']) {
    checkString(value[key], `sonar.${key}`, errors, 300, true);
  }
  checkNullableString(value['reason'], 'sonar.reason', errors, 500);
  checkUrl(value['dashboardUrl'], 'sonar.dashboardUrl', errors, true);
}

function validateProvenance(value: unknown, prefix: string, errors: string[]): void {
  if (value === null) return;
  if (!isRecord(value)) {
    errors.push(`${prefix} must be an object or null`);
    return;
  }
  requireKeys(
    value,
    ['runId', 'runUrl', 'commit', 'branch', 'pullRequest', 'capturedAt', 'status', 'scope'],
    prefix,
    errors,
  );
  if (!isCountOrNull(value['runId']))
    errors.push(`${prefix}.runId must be a non-negative integer or null`);
  checkUrl(value['runUrl'], `${prefix}.runUrl`, errors, true);
  for (const key of ['commit', 'branch'])
    checkString(value[key], `${prefix}.${key}`, errors, 300, true);
  if (!isCountOrNull(value['pullRequest']))
    errors.push(`${prefix}.pullRequest must be a non-negative integer or null`);
  if (value['capturedAt'] !== null && !isIsoTimestamp(value['capturedAt']))
    errors.push(`${prefix}.capturedAt must be an ISO timestamp or null`);
  checkNullableString(value['status'], `${prefix}.status`, errors, 100);
  checkNullableString(value['scope'], `${prefix}.scope`, errors, 100);
}

function validateCounts(value: unknown, prefix: string, errors: string[]): void {
  if (value === null) return;
  if (!isRecord(value)) {
    errors.push(`${prefix} must be an object or null`);
    return;
  }
  for (const key of ['changed', 'new', 'removed', 'unchanged']) {
    if (!isCountOrNull(value[key])) errors.push(`${prefix}.${key} must be a non-negative integer`);
  }
}

function validateVisualBaseline(value: unknown, errors: string[]): void {
  if (!isRecord(value)) {
    errors.push('visual.baseline must be an object');
    return;
  }
  requireKeys(value, ['status', 'label', 'reason', 'provenance'], 'visual.baseline', errors);
  checkString(value['status'], 'visual.baseline.status', errors, 100);
  checkString(value['label'], 'visual.baseline.label', errors, 500, true);
  checkNullableString(value['reason'], 'visual.baseline.reason', errors, 500);
  validateProvenance(value['provenance'], 'visual.baseline.provenance', errors);
}

function validateVisualCapture(value: unknown, errors: string[]): void {
  if (!isRecord(value)) {
    errors.push('visual.capture must be an object');
    return;
  }
  requireKeys(value, ['status', 'scope', 'complete'], 'visual.capture', errors);
  checkString(value['status'], 'visual.capture.status', errors, 100);
  checkString(value['scope'], 'visual.capture.scope', errors, 100);
  if (value['complete'] !== null && typeof value['complete'] !== 'boolean') {
    errors.push('visual.capture.complete must be boolean or null');
  }
}

function validateVisualComparison(value: unknown, errors: string[]): void {
  if (!isRecord(value)) {
    errors.push('visual.comparison must be an object');
    return;
  }
  requireKeys(
    value,
    ['status', 'complete', 'comparable', 'reason', 'counts'],
    'visual.comparison',
    errors,
  );
  checkString(value['status'], 'visual.comparison.status', errors, 100);
  if (value['complete'] !== null && typeof value['complete'] !== 'boolean') {
    errors.push('visual.comparison.complete must be boolean or null');
  }
  if (value['comparable'] !== null && typeof value['comparable'] !== 'boolean') {
    errors.push('visual.comparison.comparable must be boolean or null');
  }
  checkNullableString(value['reason'], 'visual.comparison.reason', errors, 500);
  validateCounts(value['counts'], 'visual.comparison.counts', errors);
}

function validateVisual(value: unknown, errors: string[]): void {
  if (!isRecord(value)) {
    errors.push('visual must be an object');
    return;
  }
  requireKeys(
    value,
    ['status', 'scope', 'reason', 'baseline', 'capture', 'comparison', 'counts'],
    'visual',
    errors,
  );
  checkString(value['status'], 'visual.status', errors, 100);
  checkString(value['scope'], 'visual.scope', errors, 100);
  checkNullableString(value['reason'], 'visual.reason', errors, 500);
  validateVisualBaseline(value['baseline'], errors);
  validateVisualCapture(value['capture'], errors);
  validateVisualComparison(value['comparison'], errors);
  validateCounts(value['counts'], 'visual.counts', errors);
}

function validateTimings(value: unknown, errors: string[]): void {
  if (!isRecord(value)) {
    errors.push('timings must be an object');
    return;
  }
  requireKeys(
    value,
    ['status', 'elapsedSeconds', 'completedJobSeconds', 'reason', 'jobs'],
    'timings',
    errors,
  );
  checkString(value['status'], 'timings.status', errors, 100);
  if (!isNullableNumber(value['elapsedSeconds']))
    errors.push('timings.elapsedSeconds must be a non-negative number or null');
  if (!isNullableNumber(value['completedJobSeconds']))
    errors.push('timings.completedJobSeconds must be a non-negative number or null');
  checkNullableString(value['reason'], 'timings.reason', errors, 500);
  if (!Array.isArray(value['jobs']) || value['jobs'].length > 100) {
    errors.push('timings.jobs must be a bounded array');
    return;
  }
  value['jobs'].forEach((job, index) => {
    const prefix = `timings.jobs[${index}]`;
    if (!isRecord(job)) {
      errors.push(`${prefix} must be an object`);
      return;
    }
    requireKeys(job, ['id', 'name', 'conclusion', 'durationSeconds', 'url'], prefix, errors);
    if (!isCountOrNull(job['id']))
      errors.push(`${prefix}.id must be a non-negative integer or null`);
    checkString(job['name'], `${prefix}.name`, errors, 300);
    checkString(job['conclusion'], `${prefix}.conclusion`, errors, 100, true);
    if (!isNullableNumber(job['durationSeconds']))
      errors.push(`${prefix}.durationSeconds must be a non-negative number or null`);
    checkUrl(job['url'], `${prefix}.url`, errors, true);
  });
}

function validateDiagnostics(value: unknown, errors: string[]): void {
  if (!Array.isArray(value) || value.length > 100) {
    errors.push('diagnostics must be a bounded array');
    return;
  }
  value.forEach((item, index) => {
    const prefix = `diagnostics[${index}]`;
    if (!isRecord(item)) {
      errors.push(`${prefix} must be an object`);
      return;
    }
    requireKeys(item, ['severity', 'code', 'message', 'checkId', 'url'], prefix, errors);
    if (!['error', 'warning', 'info'].includes(String(item['severity']))) {
      errors.push(`${prefix}.severity is not supported`);
    }
    checkString(item['code'], `${prefix}.code`, errors, 100);
    checkString(item['message'], `${prefix}.message`, errors, 1000);
    checkNullableString(item['checkId'], `${prefix}.checkId`, errors, 100);
    if (item['url'] !== null) checkUrl(item['url'], `${prefix}.url`, errors, false);
  });
}

function validateLinks(value: unknown, errors: string[]): void {
  if (!Array.isArray(value) || value.length > 100) {
    errors.push('links must be a bounded array');
    return;
  }
  value.forEach((item, index) => {
    const prefix = `links[${index}]`;
    if (!isRecord(item)) {
      errors.push(`${prefix} must be an object`);
      return;
    }
    requireKeys(item, ['label', 'url', 'kind'], prefix, errors);
    checkString(item['label'], `${prefix}.label`, errors, 200);
    checkUrl(item['url'], `${prefix}.url`, errors, false);
    if (
      typeof item['kind'] !== 'string' ||
      !(DASHBOARD_LINK_KINDS as readonly string[]).includes(item['kind'])
    ) {
      errors.push(`${prefix}.kind is not supported`);
    }
  });
}

function validateDashboardHeader(value: Record<string, unknown>, errors: string[]): void {
  if (value['schemaVersion'] !== DASHBOARD_SCHEMA_VERSION) {
    errors.push(`schemaVersion must be ${DASHBOARD_SCHEMA_VERSION}`);
  }
  if (value['kind'] !== DASHBOARD_KIND) errors.push(`kind must be ${DASHBOARD_KIND}`);
  if (!isIsoTimestamp(value['generatedAt'])) errors.push('generatedAt must be an ISO timestamp');
  checkString(value['repository'], 'repository', errors, 200);
  checkString(value['status'], 'status', errors, 100);
  checkString(value['reportingStatus'], 'reportingStatus', errors, 100);
  if (value['noAffected'] !== null && typeof value['noAffected'] !== 'boolean') {
    errors.push('noAffected must be boolean or null');
  }
}

function validateDashboardRun(value: unknown, errors: string[]): void {
  if (!isRecord(value)) {
    errors.push('run must be an object');
    return;
  }
  requireKeys(
    value,
    [
      'id',
      'attempt',
      'url',
      'event',
      'workflow',
      'status',
      'conclusion',
      'title',
      'elapsedSeconds',
    ],
    'run',
    errors,
  );
  if (!isCountOrNull(value['id'])) errors.push('run.id must be a non-negative integer or null');
  if (!isCountOrNull(value['attempt']) || (value['attempt'] as number) < 1) {
    errors.push('run.attempt must be a positive integer');
  }
  checkUrl(value['url'], 'run.url', errors, true);
  for (const key of ['event', 'workflow', 'status', 'conclusion', 'title']) {
    checkString(
      value[key],
      `run.${key}`,
      errors,
      key === 'title' ? 300 : 100,
      key === 'conclusion' || key === 'title',
    );
  }
  if (!isNullableNumber(value['elapsedSeconds'])) {
    errors.push('run.elapsedSeconds must be a non-negative number or null');
  }
}

function validateDashboardCandidate(value: unknown, errors: string[]): void {
  if (!isRecord(value)) {
    errors.push('candidate must be an object');
    return;
  }
  requireKeys(value, ['sha', 'ref', 'baseRef', 'baseSha', 'pullRequest'], 'candidate', errors);
  for (const key of ['sha', 'ref', 'baseRef', 'baseSha']) {
    checkString(value[key], `candidate.${key}`, errors, 300, true);
  }
  if (!isCountOrNull(value['pullRequest'])) {
    errors.push('candidate.pullRequest must be a non-negative integer or null');
  }
}

function validateProducers(value: unknown, errors: string[]): void {
  if (!Array.isArray(value) || value.length > 20) {
    errors.push('producers must be a bounded array');
    return;
  }
  value.forEach((item, index) => {
    if (!isRecord(item)) {
      errors.push(`producers[${index}] must be an object`);
      return;
    }
    requireKeys(item, ['producer', 'label', 'status'], `producers[${index}]`, errors);
    for (const key of ['producer', 'label', 'status']) {
      checkString(item[key], `producers[${index}].${key}`, errors, 200);
    }
  });
}

export function validateDashboardReport(value: unknown): DashboardValidationResult {
  if (!isRecord(value)) {
    return { valid: false, errors: ['dashboard report must be a JSON object'], report: null };
  }
  const errors: string[] = [];
  validateDashboardHeader(value, errors);
  validateDashboardRun(value['run'], errors);
  validateDashboardCandidate(value['candidate'], errors);
  validateScope(value['scope'], errors);
  validateGate(value['gate'], errors);
  validateChecks(value['checks'], errors);
  validateNx(value['nx'], errors);
  validateTests(value['tests'], errors);
  validateCoverage(value['coverage'], errors);
  validateSonar(value['sonar'], errors);
  validateVisual(value['visual'], errors);
  validateTimings(value['timings'], errors);
  validateDiagnostics(value['diagnostics'], errors);
  validateLinks(value['links'], errors);
  validateProducers(value['producers'], errors);
  if (errors.length > 0) return { valid: false, errors: errors.slice(0, 25), report: null };
  return { valid: true, errors: [], report: value as unknown as DashboardReport };
}
