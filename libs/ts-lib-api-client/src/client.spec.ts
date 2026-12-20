import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  ApiError,
  apiJson,
  friendlyMessageForStatus,
  NETWORK_ERROR_MESSAGE,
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

  it('never exposes raw error messages', () => {
    expect(
      toUserFacingMessage(new Error('BFF request failed (503): /api/households'), 'Fallback'),
    ).toBe('Fallback');
    expect(toUserFacingMessage('raw string', 'Fallback')).toBe('Fallback');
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
