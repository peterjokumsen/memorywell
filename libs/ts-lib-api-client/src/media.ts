import { apiFetch, resolveApiBaseUrl } from './client';

const mediaObjectUrls = new Set<string>();
const mediaCache = new Map<string, Promise<string | null>>();
let mediaGeneration = 0;

export function mediaApiPath(rawUrl: string): string {
  const trimmed = rawUrl.trim();
  if (!trimmed) return '';
  if (trimmed.startsWith('/api/media/')) return trimmed;
  if (trimmed.startsWith('http://') || trimmed.startsWith('https://')) {
    try {
      const parsed = new URL(trimmed);
      return parsed.pathname.startsWith('/api/media/')
        ? `${parsed.pathname}${parsed.search}`
        : trimmed;
    } catch {
      return trimmed;
    }
  }
  const base = resolveApiBaseUrl();
  if (base && trimmed.startsWith(`${base}/api/media/`)) {
    return trimmed.slice(base.length);
  }
  return trimmed;
}

/**
 * Resolves a private `/api/media/...` reference to an authenticated blob URL.
 * Non-API asset references are returned unchanged. Tokens are only sent in
 * Authorization headers and never appended to media URLs.
 */
export async function resolveAuthenticatedMediaUrl(
  rawUrl: string | undefined | null,
  fetchImpl?: typeof fetch,
): Promise<string | null> {
  const value = (rawUrl ?? '').trim();
  if (!value) return null;
  const path = mediaApiPath(value);
  if (!path.startsWith('/api/media/')) return value;
  const key = `${resolveApiBaseUrl()}|${path}`;
  const cached = mediaCache.get(key);
  if (cached) return cached;
  const generation = mediaGeneration;
  const pending = apiFetch(
    path,
    { method: 'GET', headers: { Accept: '*/*' } },
    fetchImpl ? { fetchImpl } : {},
  )
    .then(async (response) => {
      if (!response.ok) throw new Error('Media request failed');
      if (generation !== mediaGeneration) throw new Error('Media session changed');
      const blob = await response.blob();
      if (generation !== mediaGeneration) throw new Error('Media session changed');
      if (typeof URL === 'undefined' || typeof URL.createObjectURL !== 'function') {
        return null;
      }
      const objectUrl = URL.createObjectURL(blob);
      mediaObjectUrls.add(objectUrl);
      return objectUrl;
    })
    .catch(() => {
      mediaCache.delete(key);
      return null;
    });
  mediaCache.set(key, pending);
  return pending;
}

/** Revokes all cached media object URLs on sign-out or identity switch. */
export function clearMediaObjectUrls(): void {
  mediaGeneration += 1;
  mediaCache.clear();
  if (typeof URL !== 'undefined' && typeof URL.revokeObjectURL === 'function') {
    for (const objectUrl of mediaObjectUrls) {
      URL.revokeObjectURL(objectUrl);
    }
  }
  mediaObjectUrls.clear();
}
