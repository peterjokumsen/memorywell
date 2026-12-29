import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  ApiError,
  apiFetch,
  apiJson,
  createTraceparent,
  emitBrowserTelemetry,
  friendlyMessageForStatus,
  NETWORK_ERROR_MESSAGE,
  sanitizeTelemetryAttributes,
  sanitizeTelemetryPath,
  toUserFacingMessage,
  UserFacingError,
} from './index';

describe('friendlyMessageForStatus', () => {
  it.each([
    [0, NETWORK_ERROR_MESSAGE],
    [400, 'Some of the details look incorrect. Please check them and try again.'],
    [401, 'Your session has expired. Please sign in again to continue.'],
    [403, 'You do not have permission to do that.'],
    [404, 'We could not find what you were looking for. It may have been moved or removed.'],
    [408, 'The request took too long. Please try again.'],
    [409, 'That change conflicts with existing information. Please refresh and try again.'],
    [422, 'Some of the details look incorrect. Please check them and try again.'],
    [429, 'Too many requests. Please wait a moment and try again.'],
    [503, 'Something went wrong on our end. Please try again in a moment.'],
  ])('maps status %i to a client-friendly message', (status, expected) => {
    const message = friendlyMessageForStatus(status);
    expect(message).toBe(expected);
    expect(message).not.toMatch(/BFF request failed|\/api\/|\b\d{3}\b/);
  });

  it('falls back for unmapped 4xx statuses', () => {
    expect(friendlyMessageForStatus(418)).toBe(
      'We could not complete that request. Please try again.',
    );
  });
});

describe('toUserFacingMessage', () => {
  it('uses ApiError friendly messages', () => {
    const error = new ApiError(503, friendlyMessageForStatus(503), undefined, {
      path: '/api/households',
      technicalMessage: 'BFF request failed (503): /api/households',
    });
    expect(toUserFacingMessage(error, 'Fallback')).toBe(
      'Something went wrong on our end. Please try again in a moment.',
    );
  });

  it('uses UserFacingError messages', () => {
    expect(toUserFacingMessage(new UserFacingError('Try that again.'), 'Fallback')).toBe(
      'Try that again.',
    );
  });

  it('recognises safe user-facing errors across bundle boundaries', () => {
    const crossBundle = new Error('Something went wrong on our end.');
    crossBundle.name = 'ApiError';
    expect(toUserFacingMessage(crossBundle, 'Fallback')).toBe('Something went wrong on our end.');
    const rawNamed = new Error('BFF request failed (503): /api/households');
    rawNamed.name = 'TypeError';
    expect(toUserFacingMessage(rawNamed, 'Fallback')).toBe('Fallback');
  });

  it('never exposes raw error messages', () => {
    expect(
      toUserFacingMessage(new Error('BFF request failed (503): /api/households'), 'Fallback'),
    ).toBe('Fallback');
    expect(toUserFacingMessage('raw string', 'Fallback')).toBe('Fallback');
  });
});

describe('browser telemetry and trace propagation', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('creates valid unique traceparent headers', () => {
    const first = createTraceparent();
    const second = createTraceparent();
    expect(first).toMatch(/^00-[0-9a-f]{32}-[0-9a-f]{16}-01$/);
    expect(second).toMatch(/^00-[0-9a-f]{32}-[0-9a-f]{16}-01$/);
    expect(first).not.toBe(second);
  });

  it('injects traceparent into apiFetch and preserves caller traceparent', async () => {
    const fetchImpl = vi.fn().mockResolvedValue(new Response('{}', { status: 200 }));
    await apiFetch('/api/households', {}, { fetchImpl });
    const firstHeaders = (fetchImpl.mock.calls[0][1] as RequestInit).headers as Record<
      string,
      string
    >;
    expect(firstHeaders['traceparent']).toMatch(/^00-[0-9a-f]{32}-[0-9a-f]{16}-01$/);

    const supplied = '00-11111111111111111111111111111111-2222222222222222-01';
    await apiFetch('/api/households', { headers: { traceparent: supplied } }, { fetchImpl });
    const secondHeaders = (fetchImpl.mock.calls[1][1] as RequestInit).headers as Record<
      string,
      string
    >;
    expect(secondHeaders['traceparent']).toBe(supplied);
  });

  it('queues sanitized browser events without sensitive attributes', async () => {
    vi.stubGlobal('window', { __MEMWELL_TELEMETRY__: [] as unknown[] });
    const fetchImpl = vi.fn().mockResolvedValue(new Response('{}', { status: 200 }));
    await apiFetch(
      '/api/memories/123e4567-e89b-12d3-a456-426614174000?token=secret',
      {},
      { fetchImpl },
    );
    emitBrowserTelemetry('memory.event', {
      service: 'web-shell',
      status: 200,
      prompt: 'private prompt',
      token: 'secret',
      alias: 'Nana',
    });

    const queue = (
      globalThis.window as unknown as {
        __MEMWELL_TELEMETRY__: Array<{ name: string; attributes: Record<string, unknown> }>;
      }
    ).__MEMWELL_TELEMETRY__;
    expect(queue).toHaveLength(2);
    expect(queue[0].attributes.path).toBe('/api/memories/:id');
    expect(queue[1].attributes).toEqual({ service: 'web-shell', status: 200 });
    expect(sanitizeTelemetryPath('/api/flags/abcdef0123456789')).toBe('/api/flags/:id');
    expect(sanitizeTelemetryAttributes({ email: 'a@b.c', status: 200 })).toEqual({ status: 200 });
  });
});

describe('apiJson', () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('maps HTTP failures to friendly messages and keeps diagnostics in metadata', async () => {
    const log = vi.spyOn(console, 'error').mockImplementation(() => undefined);
    const fetchImpl = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ error: 'Service unavailable' }), {
        status: 503,
        headers: { 'Content-Type': 'application/json' },
      }),
    );

    const error = await apiJson('/api/households', {}, { fetchImpl }).catch((err: unknown) => err);

    expect(error).toMatchObject({
      name: 'ApiError',
      status: 503,
      path: '/api/households',
      body: { error: 'Service unavailable' },
      technicalMessage: 'BFF request failed (503): /api/households',
      message: 'Something went wrong on our end. Please try again in a moment.',
    });
    expect((error as Error).message).not.toMatch(/BFF request failed|\/api\/households/);

    expect(log).toHaveBeenCalledWith('BFF request failed (503): /api/households', {
      status: 503,
      path: '/api/households',
      detail: { error: 'Service unavailable' },
    });
  });

  it('maps network failures to a friendly message', async () => {
    const log = vi.spyOn(console, 'error').mockImplementation(() => undefined);
    const cause = new TypeError('Failed to fetch');
    const fetchImpl = vi.fn().mockRejectedValue(cause);

    await expect(apiJson('/api/households', {}, { fetchImpl })).rejects.toMatchObject({
      name: 'ApiError',
      status: 0,
      path: '/api/households',
      message: NETWORK_ERROR_MESSAGE,
      cause,
      technicalMessage: 'BFF request failed (network): /api/households',
    });
    expect(log).toHaveBeenCalledWith('BFF request failed (network): /api/households', {
      status: 0,
      path: '/api/households',
      detail: cause,
    });
  });
});

describe('runtime API configuration and auth headers', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('uses runtime base URL and registered authorization headers without logging tokens', async () => {
    const { resolveApiBaseUrl, setDefaultRequestHeadersProvider } = await import('./client');
    vi.stubGlobal('__MEMORYWELL_CONFIG__', { apiBaseUrl: 'https://api.example/' });
    expect(resolveApiBaseUrl()).toBe('https://api.example');
    setDefaultRequestHeadersProvider(() => ({ Authorization: 'Bearer synthetic-token' }));
    const fetchImpl = vi.fn().mockResolvedValue(new Response('{}', { status: 200 }));
    await apiFetch('/api/session', {}, { fetchImpl });
    expect(fetchImpl).toHaveBeenCalledWith(
      'https://api.example/api/session',
      expect.objectContaining({
        headers: expect.objectContaining({ Authorization: 'Bearer synthetic-token' }),
      }),
    );
    setDefaultRequestHeadersProvider(null);
    vi.unstubAllGlobals();
  });
});

describe('runtime config edge cases', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it('reads runtime config from meta tag, ignores invalid JSON and resolves explicit base URLs', async () => {
    const { getRuntimeConfig, resolveApiBaseUrl, apiFetch } = await import('./client');
    vi.stubGlobal('__MEMORYWELL_CONFIG__', ['not', 'an', 'object']);
    vi.stubGlobal('document', {
      querySelector: vi.fn(() => ({
        getAttribute: () => '{"apiBaseUrl":"https://meta.example/"}',
      })),
    });
    expect(getRuntimeConfig()).toEqual({ apiBaseUrl: 'https://meta.example/' });
    expect(resolveApiBaseUrl()).toBe('https://meta.example');
    expect(resolveApiBaseUrl('https://explicit.example/')).toBe('https://explicit.example');
    vi.stubGlobal('document', {
      querySelector: vi.fn(() => ({ getAttribute: () => '{not-json' })),
    });
    expect(getRuntimeConfig()).toEqual({});
    vi.stubGlobal('document', {
      querySelector: vi.fn(() => ({ getAttribute: () => '["array"]' })),
    });
    expect(getRuntimeConfig()).toEqual({});
    vi.stubGlobal('document', { querySelector: vi.fn(() => null) });
    expect(getRuntimeConfig()).toEqual({});
    const fetchImpl = vi.fn().mockResolvedValue(new Response('{}', { status: 200 }));
    await apiFetch(
      '/api/test',
      { headers: { 'X-Test': '1' } },
      { fetchImpl, baseUrl: 'https://explicit.example/' },
    );
    expect(fetchImpl).toHaveBeenCalledWith(
      'https://explicit.example/api/test',
      expect.objectContaining({ headers: expect.objectContaining({ 'X-Test': '1' }) }),
    );
  });
});
