const SAFE_API_SEGMENTS = new Set([
  'api',
  'session',
  'households',
  'chronicles',
  'contributors',
  'invites',
  'claim',
  'prompts',
  'generate',
  'chat',
  'pending',
  'memories',
  'record',
  'chronicle',
  'transcripts',
  'flags',
  'alias-history',
  'review',
  'alias',
  'apply',
  'uploads',
  'media',
  'health',
  'ready',
  'openapi.json',
]);

const TRACEPARENT = /^00-([0-9a-f]{32})-[0-9a-f]{16}-[0-9a-f]{2}$/;

export function sanitizePath(pathname: string): string {
  const path = pathname.startsWith('/') ? pathname : `/${pathname}`;
  if (path.startsWith('/.auth')) {
    return '/.auth/:route';
  }
  if (path === '/api' || path.startsWith('/api/')) {
    const segments = path
      .split('/')
      .filter((segment) => segment.length > 0)
      .map((segment, index) => {
        if (index === 0) return 'api';
        return SAFE_API_SEGMENTS.has(segment) ? segment : ':id';
      });
    return `/${segments.join('/')}`;
  }
  return path;
}

/**
 * Produces a report-safe request URL with query/fragment/credentials removed
 * and opaque API identifiers replaced. Same-origin URLs stay relative.
 */
export function sanitizeUrl(rawUrl: string, baseOrigin: string): string {
  let parsed: URL;
  try {
    parsed = new URL(rawUrl);
  } catch {
    return '[invalid-url]';
  }
  const path = sanitizePath(parsed.pathname);
  return parsed.origin === baseOrigin ? path : `${parsed.origin}${path}`;
}

export function sanitizeTraceparent(value: string | undefined): string | null {
  if (typeof value !== 'string') return null;
  const normalized = value.trim().toLowerCase();
  const match = TRACEPARENT.exec(normalized);
  return match ? match[1] : null;
}

export function sanitizeLabel(value: unknown, maxLength = 96): string | null {
  if (typeof value !== 'string') return null;
  const cleaned = value
    .replace(/[^\x20-\x7e]/g, '')
    .split('?')[0]
    .trim()
    .slice(0, maxLength);
  return cleaned.length > 0 ? cleaned : null;
}

export function sanitizeToken(value: unknown, maxLength = 64): string | null {
  if (typeof value !== 'string') return null;
  const trimmed = value.trim();
  return /^[A-Za-z0-9._-]{1,64}$/.test(trimmed) ? trimmed.slice(0, maxLength) : null;
}

export function sanitizeCacheControl(value: string | null | undefined): string | null {
  if (typeof value !== 'string') return null;
  const trimmed = value.trim();
  if (!/^[A-Za-z0-9=, .*-]+$/.test(trimmed)) return null;
  return trimmed.slice(0, 96);
}
