export function formatDuration(seconds: number | null | undefined): string {
  if (typeof seconds !== 'number' || !Number.isFinite(seconds) || seconds < 0) {
    return 'unavailable';
  }
  if (seconds < 60) {
    return Number.isInteger(seconds) ? `${seconds}s` : `${seconds.toFixed(1)}s`;
  }
  const minutes = Math.floor(seconds / 60);
  const remainder = Math.round(seconds - minutes * 60);
  return `${minutes}m ${remainder}s`;
}

export function formatCount(value: number | null | undefined): string {
  if (typeof value !== 'number' || !Number.isFinite(value) || value < 0) {
    return 'unavailable';
  }
  return new Intl.NumberFormat('en-US').format(value);
}

export function formatPercent(value: number | null | undefined): string {
  if (typeof value !== 'number' || !Number.isFinite(value) || value < 0) {
    return 'unavailable';
  }
  let text = value.toFixed(2);
  while (text.includes('.') && text.endsWith('0')) {
    text = text.slice(0, -1);
  }
  if (text.endsWith('.')) {
    text = text.slice(0, -1);
  }
  return `${text}%`;
}

export function safeHttpUrl(value: string | null | undefined): string | null {
  if (!value) return null;
  try {
    const url = new URL(value);
    return (url.protocol === 'https:' || url.protocol === 'http:') && url.hostname ? value : null;
  } catch {
    return null;
  }
}

export function shortSha(value: string | null | undefined): string {
  if (!value) return 'unavailable';
  return value.length > 12 ? value.slice(0, 12) : value;
}

export function statusLabel(status: string | null | undefined): string {
  const value = (status || 'unknown').trim();
  return value.length > 0 ? value : 'unknown';
}

export function isFailureStatus(status: string | null | undefined): boolean {
  return [
    'failure',
    'failed',
    'cancelled',
    'blocked',
    'unavailable',
    'invalid',
    'unknown',
  ].includes(status || '');
}

export function isNotApplicableStatus(status: string | null | undefined): boolean {
  return ['not-applicable', 'not-run', 'skipped', 'success', 'passed', 'compared'].includes(
    status || '',
  );
}

export function statusClass(status: string | null | undefined): string {
  if (!status || status === 'unknown' || status === 'blocked' || status === 'unavailable') {
    return 'is-warning';
  }
  if (status === 'success' || status === 'passed' || status === 'compared' || status === 'valid') {
    return 'is-success';
  }
  if (
    status === 'failure' ||
    status === 'failed' ||
    status === 'cancelled' ||
    status === 'invalid' ||
    status === 'error'
  ) {
    return 'is-failure';
  }
  return 'is-neutral';
}
