import { describe, expect, it } from 'vitest';
import {
  sanitizeCacheControl,
  sanitizeLabel,
  sanitizePath,
  sanitizeToken,
  sanitizeTraceparent,
  sanitizeUrl,
} from './sanitize';

describe('report sanitization', () => {
  const base = 'https://dev.example.test';

  it('strips credentials, queries, fragments and opaque API identifiers', () => {
    expect(
      sanitizeUrl(
        'https://dev.example.test/api/memories/123e4567-e89b-12d3-a456-426614174000?token=secret#frag',
        base,
      ),
    ).toBe('/api/memories/:id');
    expect(sanitizeUrl('https://user:pass@dev.example.test/api/households', base)).toBe(
      '/api/households',
    );
    expect(sanitizeUrl('https://dev.example.test/api/memories/chronicle/c-123', base)).toBe(
      '/api/memories/chronicle/:id',
    );
    expect(sanitizeUrl('https://dev.example.test/.auth/me?code=secret', base)).toBe(
      '/.auth/:route',
    );
    expect(sanitizeUrl('https://cdn.example.test/web-dashboard/remoteEntry.json?x=1', base)).toBe(
      'https://cdn.example.test/web-dashboard/remoteEntry.json',
    );
    expect(sanitizeUrl('not a url', base)).toBe('[invalid-url]');
    expect(sanitizePath('api/flags/f1')).toBe('/api/flags/:id');
  });

  it('extracts only valid trace IDs and safe header tokens', () => {
    expect(sanitizeTraceparent('00-0123456789abcdef0123456789abcdef-0123456789abcdef-01')).toBe(
      '0123456789abcdef0123456789abcdef',
    );
    expect(sanitizeTraceparent('00-not-valid-01')).toBeNull();
    expect(sanitizeTraceparent(undefined)).toBeNull();
    expect(sanitizeToken('memorywell-bff')).toBe('memorywell-bff');
    expect(sanitizeToken('role with spaces')).toBeNull();
    expect(sanitizeCacheControl('private, max-age=300')).toBe('private, max-age=300');
    expect(sanitizeCacheControl('bad\nheader')).toBeNull();
    expect(sanitizeLabel('  path?token=secret  ')).toBe('path');
    expect(sanitizeLabel('\u0000')).toBeNull();
  });
});
