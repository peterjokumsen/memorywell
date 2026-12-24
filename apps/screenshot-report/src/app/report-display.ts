import type { ScreenshotManifestEntry } from './manifest';

export function statusIcon(status: string): string {
  switch (status) {
    case 'changed':
      return 'Δ';
    case 'new':
      return '+';
    case 'removed':
      return '−';
    case 'unchanged':
      return '=';
    case 'expected-missing':
    case 'missing':
      return '?';
    case 'failed':
      return '!';
    case 'not-run':
      return '·';
    case 'not-applicable':
      return '—';
    case 'unsupported':
      return '×';
    case 'unknown':
      return '?';
    case 'not-present':
      return '○';
    default:
      return '•';
  }
}

export function formatInteger(value: number): string {
  return new Intl.NumberFormat('en-US').format(value);
}

export function groupKey(platform: string, app: string): string {
  return `${platform}/${app}`;
}

export function groupPanelId(platform: string, app: string): string {
  const slug = `${platform}-${app}`.replace(/[^a-z0-9-]+/gi, '-').toLowerCase();
  return `report-group-${slug}`;
}

export function imageCaption(entry: ScreenshotManifestEntry, kind: string): string {
  return `${entry.platform} / ${entry.app} / ${entry.device} / ${entry.state} — ${kind}`;
}

export function downloadName(entry: ScreenshotManifestEntry, kind: string): string {
  return `${entry.app}-${entry.device}-${entry.state}-${kind}.png`;
}

export function sameEntry(left: ScreenshotManifestEntry, right: ScreenshotManifestEntry): boolean {
  return (
    left.platform === right.platform &&
    left.app === right.app &&
    left.device === right.device &&
    left.state === right.state
  );
}
