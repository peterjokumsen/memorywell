import { describe, expect, it, vi } from 'vitest';
import { ApiError, BffClient } from './index';

describe('BffClient', () => {
  it('lists households with credentials included', async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify([{ id: 'h1', name: 'Smith Family' }]), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      }),
    );

    const client = new BffClient({ fetchImpl: fetchMock });
    const households = await client.listHouseholds();

    expect(households).toEqual([{ id: 'h1', name: 'Smith Family' }]);
    expect(fetchMock).toHaveBeenCalledWith(
      '/api/households',
      expect.objectContaining({ credentials: 'include' }),
    );
  });

  it('throws ApiError with a friendly message on non-OK response', async () => {
    vi.spyOn(console, 'error').mockImplementation(() => undefined);
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ error: 'Unauthorized' }), {
        status: 401,
        headers: { 'Content-Type': 'application/json' },
      }),
    );

    const client = new BffClient({ fetchImpl: fetchMock });
    const error = await client.listHouseholds().catch((err: unknown) => err);

    expect(error).toBeInstanceOf(ApiError);
    expect((error as ApiError).message).toBe(
      'Your session has expired. Please sign in again to continue.',
    );
    expect((error as ApiError).status).toBe(401);
    expect((error as ApiError).path).toBe('/api/households');
  });

  it('maps fetch rejection to a friendly network error', async () => {
    vi.spyOn(console, 'error').mockImplementation(() => undefined);
    const fetchMock = vi.fn().mockRejectedValue(new TypeError('Failed to fetch'));

    const client = new BffClient({ fetchImpl: fetchMock });
    await expect(client.listHouseholds()).rejects.toMatchObject({
      name: 'ApiError',
      status: 0,
      message: 'We could not reach the service. Please check your connection and try again.',
    });
  });
});
