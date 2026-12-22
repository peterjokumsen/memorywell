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

function isSafeUrl(value: string): boolean {
  try {
    const url = new URL(value);
    return url.protocol === 'https:' || url.protocol === 'http:';
  } catch {
    return false;
  }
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
  const result: ScreenshotRunProvenance = {};
  let valid = true;
  const runId = value['runId'];
  if (runId !== undefined) {
    if (!(
      (typeof runId === 'string' && runId.trim().length > 0) ||
      (typeof runId === 'number' && Number.isInteger(runId) && runId >= 0)
    )) {
      errors.push(`${prefix}.runId must be a non-empty string or non-negative integer`);
      valid = false;
    } else {
      result.runId = runId;
    }
  }
  const runUrl = value['runUrl'];
  if (runUrl !== undefined) {
    if (typeof runUrl !== 'string' || !isSafeUrl(runUrl)) {
      errors.push(`${prefix}.runUrl must be an http(s) URL`);
      valid = false;
    } else {
      result.runUrl = runUrl;
    }
  }
  for (const field of ['commit', 'branch'] as const) {
    const fieldValue = value[field];
    if (fieldValue !== undefined) {
      if (!isNonEmptyString(fieldValue)) {
        errors.push(`${prefix}.${field} must be a non-empty string`);
        valid = false;
      } else {
        result[field] = fieldValue;
      }
    }
  }
  const pullRequest = value['pullRequest'];
  if (pullRequest !== undefined) {
    if (typeof pullRequest !== 'number' || !Number.isInteger(pullRequest) || pullRequest <= 0) {
      errors.push(`${prefix}.pullRequest must be a positive integer`);
      valid = false;
    } else {
      result.pullRequest = pullRequest;
    }
  }
  const capturedAt = value['capturedAt'];
  if (capturedAt !== undefined) {
    if (typeof capturedAt !== 'string' || Number.isNaN(Date.parse(capturedAt))) {
      errors.push(`${prefix}.capturedAt must be an ISO timestamp`);
      valid = false;
    } else {
      result.capturedAt = capturedAt;
    }
  }
  const status = value['status'];
  if (status !== undefined) {
    if (!isAllowedValue(status, CAPTURE_STATUSES)) {
      errors.push(`${prefix}.status is not a supported run status`);
      valid = false;
    } else {
      result.status = status;
    }
  }
  const scope = value['scope'];
  if (scope !== undefined) {
    if (!isAllowedValue(scope, CAPTURE_SCOPES)) {
      errors.push(`${prefix}.scope is not a supported capture scope`);
      valid = false;
    } else {
      result.scope = scope;
    }
  }
  return valid ? result : null;
}

function validateCaptureInfo(value: unknown, errors: string[]): ScreenshotCaptureInfo | null {
  if (!isRecord(value)) {
    errors.push('capture must be an object');
    return null;
  }
  const result: ScreenshotCaptureInfo = {};
  let valid = true;
  if (value['status'] !== undefined) {
    if (!isAllowedValue(value['status'], CAPTURE_STATUSES)) {
      errors.push('capture.status is not a supported capture status');
      valid = false;
    } else {
      result.status = value['status'];
    }
  }
  if (value['scope'] !== undefined) {
    if (!isAllowedValue(value['scope'], CAPTURE_SCOPES)) {
      errors.push('capture.scope is not a supported capture scope');
      valid = false;
    } else {
      result.scope = value['scope'];
    }
  }
  if (value['complete'] !== undefined) {
    if (typeof value['complete'] !== 'boolean') {
      errors.push('capture.complete must be a boolean');
      valid = false;
    } else {
      result.complete = value['complete'];
    }
  }
  if (value['apps'] !== undefined) {
    if (!Array.isArray(value['apps']) || !value['apps'].every(isNonEmptyString)) {
      errors.push('capture.apps must be an array of non-empty strings');
      valid = false;
    } else {
      result.apps = [...value['apps']];
    }
  }
  if (value['run'] !== undefined) {
    const run = validateRunProvenance('capture.run', value['run'], errors);
    if (!run) valid = false;
    else result.run = run;
  }
  return valid ? result : null;
}

function validateComparisonInfo(value: unknown, errors: string[]): ScreenshotComparisonInfo | null {
  if (!isRecord(value)) {
    errors.push('comparison must be an object');
    return null;
  }
  const result: ScreenshotComparisonInfo = {};
  let valid = true;
  if (value['status'] !== undefined) {
    if (!isAllowedValue(value['status'], COMPARISON_STATUSES)) {
      errors.push('comparison.status is not a supported comparison status');
      valid = false;
    } else {
      result.status = value['status'];
    }
  }
  if (value['complete'] !== undefined) {
    if (typeof value['complete'] !== 'boolean') {
      errors.push('comparison.complete must be a boolean');
      valid = false;
    } else {
      result.complete = value['complete'];
    }
  }
  if (value['run'] !== undefined) {
    const run = validateRunProvenance('comparison.run', value['run'], errors);
    if (!run) valid = false;
    else result.run = run;
  }
  return valid ? result : null;
}

/**
 * Runtime validator for the platform-agnostic screenshot manifest contract.
 */
export function validateManifest(value: unknown): ManifestValidationResult {
  const errors: string[] = [];
  if (!isRecord(value)) {
    return {
      valid: false,
      errors: ['manifest must be a JSON object'],
      manifest: null,
      summary: emptySummary(),
    };
  }
  if (value['schemaVersion'] !== 1) {
    errors.push('schemaVersion must be 1');
  }
  const generatedAt = value['generatedAt'];
  if (typeof generatedAt !== 'string' || Number.isNaN(Date.parse(generatedAt))) {
    errors.push('generatedAt must be an ISO timestamp');
  }
  const baselineValue = value['baseline'];
  let baseline: ScreenshotBaseline | undefined;
  if (baselineValue !== undefined) {
    if (!isRecord(baselineValue) || !isNonEmptyString(baselineValue['label'])) {
      errors.push('baseline.label must be a non-empty string');
    } else {
      baseline = { label: baselineValue['label'] };
      if (baselineValue['run'] !== undefined) {
        const run = validateRunProvenance('baseline.run', baselineValue['run'], errors);
        if (run) baseline.run = run;
      }
    }
  }
  let current: ScreenshotRunProvenance | undefined;
  if (value['current'] !== undefined) {
    const run = validateRunProvenance('current', value['current'], errors);
    if (run) current = run;
  }
  let capture: ScreenshotCaptureInfo | undefined;
  if (value['capture'] !== undefined) {
    const parsed = validateCaptureInfo(value['capture'], errors);
    if (parsed) capture = parsed;
  }
  let comparison: ScreenshotComparisonInfo | undefined;
  if (value['comparison'] !== undefined) {
    const parsed = validateComparisonInfo(value['comparison'], errors);
    if (parsed) comparison = parsed;
  }
  const entriesValue = value['entries'];
  const entries: ScreenshotManifestEntry[] = [];
  if (!Array.isArray(entriesValue)) {
    errors.push('entries must be an array');
  } else {
    const seen = new Set<string>();
    entriesValue.forEach((entryValue, index) => {
      const entry = validateEntry(entryValue, index, seen, errors);
      if (entry) {
        entries.push(entry);
      }
    });
  }
  const expected = summarizeEntries(entries);
  const summary = validateSummary(value['summary'], expected, errors);
  if (errors.length > 0) {
    return { valid: false, errors, manifest: null, summary: expected };
  }
  const manifest: ScreenshotManifest = {
    schemaVersion: 1,
    generatedAt: generatedAt as string,
    summary,
    entries,
  };
  if (baseline) manifest.baseline = baseline;
  if (current) manifest.current = current;
  if (capture) manifest.capture = capture;
  if (comparison) manifest.comparison = comparison;
  return { valid: true, errors: [], manifest, summary };
}
