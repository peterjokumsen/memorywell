import type { ScreenshotManifestEntry } from './manifest';

export const REPORT_SORT_OPTIONS = [
  'default',
  'largest-change',
  'smallest-change',
  'app',
  'device',
  'status',
] as const;

export type ReportSortKey = (typeof REPORT_SORT_OPTIONS)[number];

export function changePercent(entry: ScreenshotManifestEntry): number | null {
  if (entry.status !== 'changed') return null;
  const diff = entry.diffPixels;
  const total = entry.comparisonPixels;
  if (
    typeof diff !== 'number' ||
    typeof total !== 'number' ||
    !Number.isInteger(diff) ||
    !Number.isInteger(total) ||
    diff <= 0 ||
    total <= 0 ||
    diff > total
  ) {
    return null;
  }
  return (100 * diff) / total;
}

export function formatChangePercent(entry: ScreenshotManifestEntry): string {
  const percent = changePercent(entry);
  if (percent === null) return 'Unavailable';
  if (percent >= 0.01) {
    return `${percent.toFixed(2)}%`;
  }
  for (let decimals = 4; decimals <= 20; decimals += 2) {
    const formatted = percent.toFixed(decimals);
    if (Number(formatted) > 0) {
      return `${formatted}%`;
    }
  }
  return '>0% (below 0.00000000000000000001%)';
}

export function formatInteger(value: number): string {
  return new Intl.NumberFormat('en-US').format(value);
}

export function metricLabel(entry: ScreenshotManifestEntry): string {
  if (entry.status === 'changed') {
    const percent = changePercent(entry);
    if (
      percent === null ||
      entry.diffPixels === undefined ||
      entry.comparisonPixels === undefined
    ) {
      return 'Comparison metrics unavailable';
    }
    return `${formatInteger(entry.diffPixels)} of ${formatInteger(
      entry.comparisonPixels,
    )} pixels changed (${formatChangePercent(entry)})`;
  }
  switch (entry.status) {
    case 'new':
      return 'New screenshot — no baseline comparison';
    case 'removed':
      return 'Removed screenshot — baseline only';
    case 'unchanged':
      return 'No visual change detected';
  }
}

const STATUS_ORDER: Record<ScreenshotManifestEntry['status'], number> = {
  changed: 0,
  unchanged: 1,
  new: 2,
  removed: 3,
};

function baseCompare(left: ScreenshotManifestEntry, right: ScreenshotManifestEntry): number {
  for (const field of ['platform', 'app', 'device', 'state'] as const) {
    const comparison = left[field].localeCompare(right[field]);
    if (comparison !== 0) return comparison;
  }
  return 0;
}

function metricSort(
  left: ScreenshotManifestEntry,
  right: ScreenshotManifestEntry,
  direction: 1 | -1,
): number {
  const leftPercent = changePercent(left);
  const rightPercent = changePercent(right);
  if (leftPercent !== null && rightPercent !== null) {
    if (leftPercent !== rightPercent) return (leftPercent - rightPercent) * direction;
    if ((left.diffPixels ?? 0) !== (right.diffPixels ?? 0)) {
      return ((left.diffPixels ?? 0) - (right.diffPixels ?? 0)) * direction;
    }
    return baseCompare(left, right);
  }
  if (leftPercent !== null) return -1;
  if (rightPercent !== null) return 1;
  const statusComparison = STATUS_ORDER[left.status] - STATUS_ORDER[right.status];
  if (statusComparison !== 0) return statusComparison;
  return baseCompare(left, right);
}

export function sortEntries(
  entries: readonly ScreenshotManifestEntry[],
  sortKey: ReportSortKey,
): ScreenshotManifestEntry[] {
  const sorted = [...entries];
  switch (sortKey) {
    case 'largest-change':
      return sorted.sort((left, right) => metricSort(left, right, -1));
    case 'smallest-change':
      return sorted.sort((left, right) => metricSort(left, right, 1));
    case 'app':
      return sorted.sort(
        (left, right) =>
          left.app.localeCompare(right.app) ||
          left.device.localeCompare(right.device) ||
          left.platform.localeCompare(right.platform) ||
          left.state.localeCompare(right.state),
      );
    case 'device':
      return sorted.sort(
        (left, right) =>
          left.device.localeCompare(right.device) ||
          left.app.localeCompare(right.app) ||
          left.platform.localeCompare(right.platform) ||
          left.state.localeCompare(right.state),
      );
    case 'status':
      return sorted.sort(
        (left, right) =>
          STATUS_ORDER[left.status] - STATUS_ORDER[right.status] || baseCompare(left, right),
      );
    case 'default':
      return sorted;
  }
}

export function sortOptionLabel(sortKey: ReportSortKey): string {
  switch (sortKey) {
    case 'default':
      return 'Default order';
    case 'largest-change':
      return 'Largest change first';
    case 'smallest-change':
      return 'Smallest change first';
    case 'app':
      return 'App name';
    case 'device':
      return 'Device';
    case 'status':
      return 'Status';
  }
}
