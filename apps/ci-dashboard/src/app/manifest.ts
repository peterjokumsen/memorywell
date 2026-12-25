export const SCREENSHOT_PLATFORMS = ['web', 'mobile'] as const;
export type ScreenshotPlatform = (typeof SCREENSHOT_PLATFORMS)[number];

export const SCREENSHOT_STATUSES = ['changed', 'new', 'removed', 'unchanged'] as const;
export type ScreenshotStatus = (typeof SCREENSHOT_STATUSES)[number];

export const CAPTURE_STATUSES = ['succeeded', 'failed', 'partial', 'not-run', 'unknown'] as const;
export type CaptureStatus = (typeof CAPTURE_STATUSES)[number];

export const COMPARISON_STATUSES = [
  'compared',
  'awaiting-baseline',
  'unavailable',
  'failed',
  'not-run',
  'unknown',
] as const;
export type ComparisonStatus = (typeof COMPARISON_STATUSES)[number];

export const CAPTURE_SCOPES = ['full', 'affected', 'unknown'] as const;
export type CaptureScope = (typeof CAPTURE_SCOPES)[number];

export interface ScreenshotRunProvenance {
  runId?: string | number;
  runUrl?: string;
  commit?: string;
  branch?: string;
  pullRequest?: number;
  capturedAt?: string;
  status?: CaptureStatus;
  scope?: CaptureScope;
}

export interface ScreenshotCaptureInfo {
  status?: CaptureStatus;
  scope?: CaptureScope;
  complete?: boolean;
  apps?: string[];
  run?: ScreenshotRunProvenance;
}

export interface ScreenshotComparisonInfo {
  status?: ComparisonStatus;
  complete?: boolean;
  run?: ScreenshotRunProvenance;
}

export interface ScreenshotBaseline {
  label: string;
  run?: ScreenshotRunProvenance;
}

export const EXPECTED_SCENARIO_THEMES = ['light', 'dark', 'both', 'any'] as const;
export type ExpectedScenarioTheme = (typeof EXPECTED_SCENARIO_THEMES)[number];

export const EXPECTED_SCENARIO_OUTCOMES = [
  'expected',
  'unsupported',
  'not-applicable',
  'not-run',
  'unknown',
] as const;
export type ExpectedScenarioOutcome = (typeof EXPECTED_SCENARIO_OUTCOMES)[number];

export interface ExpectedScreenshotScenario {
  platform: ScreenshotPlatform;
  app: string;
  device: string;
  state: string;
  theme?: ExpectedScenarioTheme;
  outcome?: ExpectedScenarioOutcome;
}

export interface ScreenshotImages {
  current?: string;
  previous?: string;
  diff?: string;
}

export interface ScreenshotManifestEntry {
  platform: ScreenshotPlatform;
  app: string;
  device: string;
  state: string;
  status: ScreenshotStatus;
  images: ScreenshotImages;
  diffPixels?: number;
  comparisonPixels?: number;
}

export interface ScreenshotManifestSummary {
  changed: number;
  new: number;
  removed: number;
  unchanged: number;
  total: number;
}

export interface ScreenshotManifest {
  schemaVersion: 1;
  generatedAt: string;
  baseline?: ScreenshotBaseline;
  current?: ScreenshotRunProvenance;
  capture?: ScreenshotCaptureInfo;
  comparison?: ScreenshotComparisonInfo;
  expected?: ExpectedScreenshotScenario[];
  summary: ScreenshotManifestSummary;
  entries: ScreenshotManifestEntry[];
}

export interface ManifestValidationResult {
  valid: boolean;
  errors: string[];
  manifest: ScreenshotManifest | null;
  summary: ScreenshotManifestSummary;
}

export function emptySummary(): ScreenshotManifestSummary {
  return { changed: 0, new: 0, removed: 0, unchanged: 0, total: 0 };
}

export function summarizeEntries(
  entries: readonly ScreenshotManifestEntry[],
): ScreenshotManifestSummary {
  const summary = emptySummary();
  for (const entry of entries) {
    summary[entry.status] += 1;
  }
  summary.total = entries.length;
  return summary;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function isNonEmptyString(value: unknown): value is string {
  return typeof value === 'string' && value.trim().length > 0;
}

function isCount(value: unknown): value is number {
  return typeof value === 'number' && Number.isInteger(value) && value >= 0;
}

function isPlatform(value: unknown): value is ScreenshotPlatform {
  return typeof value === 'string' && (SCREENSHOT_PLATFORMS as readonly string[]).includes(value);
}

function isStatus(value: unknown): value is ScreenshotStatus {
  return typeof value === 'string' && (SCREENSHOT_STATUSES as readonly string[]).includes(value);
}

function isSafeRelativePath(value: string): boolean {
  if (value.includes('\\') || value.includes(':') || value.startsWith('/')) {
    return false;
  }
  return value.split('/').every((segment) => segment !== '' && segment !== '.' && segment !== '..');
}

function validateImages(
  prefix: string,
  status: ScreenshotStatus,
  images: Record<string, unknown>,
  errors: string[],
): ScreenshotImages | null {
  const result: ScreenshotImages = {};
  let valid = true;
  for (const field of ['current', 'previous', 'diff'] as const) {
    const value = images[field];
    if (value === undefined) {
      continue;
    }
    if (!isNonEmptyString(value) || !isSafeRelativePath(value)) {
      errors.push(`${prefix}.images.${field} must be a relative path inside the report`);
      valid = false;
      continue;
    }
    result[field] = value;
  }
  const required: Array<[keyof ScreenshotImages, string]> = [];
  if (status === 'changed') {
    required.push(['current', 'changed'], ['previous', 'changed'], ['diff', 'changed']);
  } else if (status === 'new' || status === 'unchanged') {
    required.push(['current', status]);
  } else {
    required.push(['previous', status]);
  }
  for (const [field, label] of required) {
    if (!result[field]) {
      errors.push(`${prefix}.images.${field} is required for ${label} entries`);
      valid = false;
    }
  }
  return valid ? result : null;
}

function validateEntryIdentity(
  prefix: string,
  value: Record<string, unknown>,
  errors: string[],
): boolean {
  let valid = true;
  if (!isPlatform(value['platform'])) {
    errors.push(`${prefix}.platform must be web or mobile`);
    valid = false;
  }
  for (const field of ['app', 'device', 'state'] as const) {
    if (!isNonEmptyString(value[field])) {
      errors.push(`${prefix}.${field} must be a non-empty string`);
      valid = false;
    }
  }
  return valid;
}

function validatePixelFields(
  prefix: string,
  value: Record<string, unknown>,
  status: ScreenshotStatus,
  errors: string[],
): boolean {
  let valid = true;
  for (const field of ['diffPixels', 'comparisonPixels'] as const) {
    if (value[field] !== undefined && !isCount(value[field])) {
      errors.push(`${prefix}.${field} must be a non-negative integer`);
      valid = false;
    }
  }
  if (status !== 'changed') {
    return valid;
  }
  for (const field of ['diffPixels', 'comparisonPixels'] as const) {
    if (typeof value[field] !== 'number' || value[field] <= 0) {
      errors.push(`${prefix}.${field} must be greater than 0 for changed entries`);
      valid = false;
    }
  }
  return valid;
}

function toEntry(
  value: Record<string, unknown>,
  status: ScreenshotStatus,
  images: ScreenshotImages,
): ScreenshotManifestEntry {
  const entry: ScreenshotManifestEntry = {
    platform: value['platform'] as ScreenshotPlatform,
    app: value['app'] as string,
    device: value['device'] as string,
    state: value['state'] as string,
    status,
    images,
  };
  for (const field of ['diffPixels', 'comparisonPixels'] as const) {
    const count = value[field];
    if (typeof count === 'number') {
      entry[field] = count;
    }
  }
  return entry;
}

function validateEntry(
  value: unknown,
  index: number,
  seen: Set<string>,
  errors: string[],
): ScreenshotManifestEntry | null {
  const prefix = `entries[${index}]`;
  if (!isRecord(value)) {
    errors.push(`${prefix} must be an object`);
    return null;
  }
  let valid = validateEntryIdentity(prefix, value, errors);
  const status = value['status'];
  if (!isStatus(status)) {
    errors.push(`${prefix}.status must be changed, new, removed, or unchanged`);
    return null;
  }
  if (!isRecord(value['images'])) {
    errors.push(`${prefix}.images must be an object`);
    return null;
  }
  const images = validateImages(prefix, status, value['images'], errors);
  if (!images) {
    valid = false;
  }
  if (!validatePixelFields(prefix, value, status, errors)) {
    valid = false;
  }
  if (!valid || !images) {
    return null;
  }
  const entry = toEntry(value, status, images);
  const key = `${entry.platform}/${entry.app}/${entry.device}/${entry.state}`;
  if (seen.has(key)) {
    errors.push(`${prefix} duplicates ${key}`);
    return null;
  }
  seen.add(key);
  return entry;
}

function validateSummary(
  value: unknown,
  expected: ScreenshotManifestSummary,
  errors: string[],
): ScreenshotManifestSummary {
  if (!isRecord(value)) {
    errors.push('summary must be an object');
    return expected;
  }
  const fields = ['changed', 'new', 'removed', 'unchanged', 'total'] as const;
  for (const field of fields) {
    if (!isCount(value[field])) {
      errors.push(`summary.${field} must be a non-negative integer`);
      return expected;
    }
  }
  const summary: ScreenshotManifestSummary = {
    changed: value['changed'] as number,
    new: value['new'] as number,
    removed: value['removed'] as number,
    unchanged: value['unchanged'] as number,
    total: value['total'] as number,
  };
  if (
    summary.changed !== expected.changed ||
    summary.new !== expected.new ||
    summary.removed !== expected.removed ||
    summary.unchanged !== expected.unchanged ||
    summary.total !== expected.total
  ) {
    errors.push('summary counts do not match entries');
  }
  return summary;
}

function isAllowedValue<T extends string>(value: unknown, allowed: readonly T[]): value is T {
  return typeof value === 'string' && (allowed as readonly string[]).includes(value);
}

function isCaptureStatus(value: unknown): value is CaptureStatus {
  return isAllowedValue(value, CAPTURE_STATUSES);
}

function isComparisonStatus(value: unknown): value is ComparisonStatus {
  return isAllowedValue(value, COMPARISON_STATUSES);
}

function isCaptureScope(value: unknown): value is CaptureScope {
  return isAllowedValue(value, CAPTURE_SCOPES);
}

function isBooleanValue(value: unknown): value is boolean {
  return typeof value === 'boolean';
}

function isStringArray(value: unknown): value is string[] {
  return Array.isArray(value) && value.every(isNonEmptyString);
}

function isSafeUrl(value: string): boolean {
  try {
    const url = new URL(value);
    return url.protocol === 'https:' || url.protocol === 'http:';
  } catch {
    return false;
  }
}

function isRunIdValue(value: unknown): value is string | number {
  return (
    (typeof value === 'string' && value.trim().length > 0) ||
    (typeof value === 'number' && Number.isInteger(value) && value >= 0)
  );
}

function isSafeRunUrl(value: unknown): value is string {
  return typeof value === 'string' && isSafeUrl(value);
}

function isIsoTimestamp(value: unknown): value is string {
  return typeof value === 'string' && !Number.isNaN(Date.parse(value));
}

function isPositiveInteger(value: unknown): value is number {
  return typeof value === 'number' && Number.isInteger(value) && value > 0;
}

function readOptional<T>(
  record: Record<string, unknown>,
  field: string,
  prefix: string,
  predicate: (value: unknown) => value is T,
  message: string,
  errors: string[],
): T | undefined {
  const value = record[field];
  if (value === undefined) return undefined;
  if (predicate(value)) return value;
  errors.push(`${prefix}.${message}`);
  return undefined;
}

function validateRunProvenance(
  prefix: string,
  value: unknown,
  errors: string[],
): ScreenshotRunProvenance | null {
  if (!isRecord(value)) {
    errors.push(`${prefix} must be an object`);
    return null;
  }
  const before = errors.length;
  const result: ScreenshotRunProvenance = {};
  const runId = readOptional(
    value,
    'runId',
    prefix,
    isRunIdValue,
    'runId must be a non-empty string or non-negative integer',
    errors,
  );
  if (runId !== undefined) result.runId = runId;
  const runUrl = readOptional(
    value,
    'runUrl',
    prefix,
    isSafeRunUrl,
    'runUrl must be an http(s) URL',
    errors,
  );
  if (runUrl !== undefined) result.runUrl = runUrl;
  const commit = readOptional(
    value,
    'commit',
    prefix,
    isNonEmptyString,
    'commit must be a non-empty string',
    errors,
  );
  if (commit !== undefined) result.commit = commit;
  const branch = readOptional(
    value,
    'branch',
    prefix,
    isNonEmptyString,
    'branch must be a non-empty string',
    errors,
  );
  if (branch !== undefined) result.branch = branch;
  const pullRequest = readOptional(
    value,
    'pullRequest',
    prefix,
    isPositiveInteger,
    'pullRequest must be a positive integer',
    errors,
  );
  if (pullRequest !== undefined) result.pullRequest = pullRequest;
  const capturedAt = readOptional(
    value,
    'capturedAt',
    prefix,
    isIsoTimestamp,
    'capturedAt must be an ISO timestamp',
    errors,
  );
  if (capturedAt !== undefined) result.capturedAt = capturedAt;
  const status = readOptional(
    value,
    'status',
    prefix,
    isCaptureStatus,
    'status is not a supported run status',
    errors,
  );
  if (status !== undefined) result.status = status;
  const scope = readOptional(
    value,
    'scope',
    prefix,
    isCaptureScope,
    'scope is not a supported capture scope',
    errors,
  );
  if (scope !== undefined) result.scope = scope;
  return errors.length === before ? result : null;
}

function validateCaptureInfo(value: unknown, errors: string[]): ScreenshotCaptureInfo | null {
  if (!isRecord(value)) {
    errors.push('capture must be an object');
    return null;
  }
  const before = errors.length;
  const result: ScreenshotCaptureInfo = {};
  const status = readOptional(
    value,
    'status',
    'capture',
    isCaptureStatus,
    'status is not a supported capture status',
    errors,
  );
  if (status !== undefined) result.status = status;
  const scope = readOptional(
    value,
    'scope',
    'capture',
    isCaptureScope,
    'scope is not a supported capture scope',
    errors,
  );
  if (scope !== undefined) result.scope = scope;
  const complete = readOptional(
    value,
    'complete',
    'capture',
    isBooleanValue,
    'complete must be a boolean',
    errors,
  );
  if (complete !== undefined) result.complete = complete;
  const apps = readOptional(
    value,
    'apps',
    'capture',
    isStringArray,
    'apps must be an array of non-empty strings',
    errors,
  );
  if (apps !== undefined) result.apps = [...apps];
  if (value['run'] !== undefined) {
    const run = validateRunProvenance('capture.run', value['run'], errors);
    if (run) result.run = run;
  }
  return errors.length === before ? result : null;
}

function validateComparisonInfo(value: unknown, errors: string[]): ScreenshotComparisonInfo | null {
  if (!isRecord(value)) {
    errors.push('comparison must be an object');
    return null;
  }
  const before = errors.length;
  const result: ScreenshotComparisonInfo = {};
  const status = readOptional(
    value,
    'status',
    'comparison',
    isComparisonStatus,
    'status is not a supported comparison status',
    errors,
  );
  if (status !== undefined) result.status = status;
  const complete = readOptional(
    value,
    'complete',
    'comparison',
    isBooleanValue,
    'complete must be a boolean',
    errors,
  );
  if (complete !== undefined) result.complete = complete;
  if (value['run'] !== undefined) {
    const run = validateRunProvenance('comparison.run', value['run'], errors);
    if (run) result.run = run;
  }
  return errors.length === before ? result : null;
}

function validateBaseline(value: unknown, errors: string[]): ScreenshotBaseline | undefined {
  if (value === undefined) return undefined;
  if (!isRecord(value) || !isNonEmptyString(value['label'])) {
    errors.push('baseline.label must be a non-empty string');
    return undefined;
  }
  const baseline: ScreenshotBaseline = { label: value['label'] };
  if (value['run'] !== undefined) {
    const run = validateRunProvenance('baseline.run', value['run'], errors);
    if (run) baseline.run = run;
  }
  return baseline;
}

function validateOptionalRun(
  value: unknown,
  prefix: string,
  errors: string[],
): ScreenshotRunProvenance | undefined {
  if (value === undefined) return undefined;
  return validateRunProvenance(prefix, value, errors) ?? undefined;
}

function validateOptionalCapture(
  value: unknown,
  errors: string[],
): ScreenshotCaptureInfo | undefined {
  if (value === undefined) return undefined;
  return validateCaptureInfo(value, errors) ?? undefined;
}

function validateOptionalComparison(
  value: unknown,
  errors: string[],
): ScreenshotComparisonInfo | undefined {
  if (value === undefined) return undefined;
  return validateComparisonInfo(value, errors) ?? undefined;
}

function validateEntries(value: unknown, errors: string[]): ScreenshotManifestEntry[] {
  const entries: ScreenshotManifestEntry[] = [];
  if (!Array.isArray(value)) {
    errors.push('entries must be an array');
    return entries;
  }
  const seen = new Set<string>();
  value.forEach((entryValue, index) => {
    const entry = validateEntry(entryValue, index, seen, errors);
    if (entry) entries.push(entry);
  });
  return entries;
}

function validateExpectedScenarios(
  value: unknown,
  errors: string[],
): ExpectedScreenshotScenario[] | null {
  if (!Array.isArray(value)) {
    errors.push('expected must be an array');
    return null;
  }
  const scenarios: ExpectedScreenshotScenario[] = [];
  const seen = new Set<string>();
  let valid = true;
  value.forEach((scenarioValue, index) => {
    const prefix = `expected[${index}]`;
    if (!isRecord(scenarioValue)) {
      errors.push(`${prefix} must be an object`);
      valid = false;
      return;
    }
    let scenarioValid = true;
    if (!isPlatform(scenarioValue['platform'])) {
      errors.push(`${prefix}.platform must be web or mobile`);
      scenarioValid = false;
    }
    for (const field of ['app', 'device', 'state'] as const) {
      if (!isNonEmptyString(scenarioValue[field])) {
        errors.push(`${prefix}.${field} must be a non-empty string`);
        scenarioValid = false;
      }
    }
    const theme = scenarioValue['theme'];
    if (theme !== undefined && !isAllowedValue(theme, EXPECTED_SCENARIO_THEMES)) {
      errors.push(`${prefix}.theme is not a supported theme`);
      scenarioValid = false;
    }
    const outcome = scenarioValue['outcome'];
    if (outcome !== undefined && !isAllowedValue(outcome, EXPECTED_SCENARIO_OUTCOMES)) {
      errors.push(`${prefix}.outcome is not a supported expected scenario outcome`);
      scenarioValid = false;
    }
    if (!scenarioValid) {
      valid = false;
      return;
    }
    const scenario: ExpectedScreenshotScenario = {
      platform: scenarioValue['platform'] as ScreenshotPlatform,
      app: scenarioValue['app'] as string,
      device: scenarioValue['device'] as string,
      state: scenarioValue['state'] as string,
    };
    if (theme !== undefined) scenario.theme = theme as ExpectedScenarioTheme;
    if (outcome !== undefined) scenario.outcome = outcome as ExpectedScenarioOutcome;
    const key = `${scenario.platform}/${scenario.app}/${scenario.device}/${scenario.state}/${scenario.theme ?? ''}`;
    if (seen.has(key)) {
      errors.push(`${prefix} duplicates ${key}`);
      valid = false;
      return;
    }
    seen.add(key);
    scenarios.push(scenario);
  });
  return valid ? scenarios : null;
}

/**
 * Runtime validator for the platform-agnostic screenshot manifest contract.
 */

export function validateManifest(value: unknown): ManifestValidationResult {
  if (!isRecord(value)) {
    return {
      valid: false,
      errors: ['manifest must be a JSON object'],
      manifest: null,
      summary: emptySummary(),
    };
  }
  const errors: string[] = [];
  if (value['schemaVersion'] !== 1) errors.push('schemaVersion must be 1');
  if (!isIsoTimestamp(value['generatedAt'])) errors.push('generatedAt must be an ISO timestamp');
  const baseline = validateBaseline(value['baseline'], errors);
  const current = validateOptionalRun(value['current'], 'current', errors);
  const capture = validateOptionalCapture(value['capture'], errors);
  const comparison = validateOptionalComparison(value['comparison'], errors);
  const expectedScenarios =
    value['expected'] === undefined
      ? undefined
      : validateExpectedScenarios(value['expected'], errors);
  const entries = validateEntries(value['entries'], errors);
  const expected = summarizeEntries(entries);
  const summary = validateSummary(value['summary'], expected, errors);
  if (errors.length > 0) {
    return { valid: false, errors, manifest: null, summary: expected };
  }
  return {
    valid: true,
    errors: [],
    manifest: {
      schemaVersion: 1,
      generatedAt: value['generatedAt'] as string,
      ...(baseline ? { baseline } : {}),
      ...(current ? { current } : {}),
      ...(capture ? { capture } : {}),
      ...(comparison ? { comparison } : {}),
      ...(expectedScenarios ? { expected: expectedScenarios } : {}),
      summary,
      entries,
    },
    summary,
  };
}
