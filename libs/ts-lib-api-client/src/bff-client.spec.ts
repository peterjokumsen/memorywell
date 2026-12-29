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

  it('creates a chronicle with optional details', async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ id: 'c1', householdId: 'h1', name: 'Theo', age: '1' }), {
        status: 201,
        headers: { 'Content-Type': 'application/json' },
      }),
    );
    const client = new BffClient({ fetchImpl: fetchMock });

    await client.createChronicle('h1', 'Theo', { age: '1' });

    expect(fetchMock).toHaveBeenCalledWith(
      '/api/chronicles',
      expect.objectContaining({
        method: 'POST',
        body: JSON.stringify({ householdId: 'h1', name: 'Theo', age: '1' }),
      }),
    );
  });

  it('creates an invitation with pending status and optional fields', async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(
        JSON.stringify({
          id: 'i1',
          householdId: 'h1',
          role: 'Full Contributor',
          canonicalRelation: 'Cousin',
          status: 'pending',
        }),
        { status: 201, headers: { 'Content-Type': 'application/json' } },
      ),
    );
    const client = new BffClient({ fetchImpl: fetchMock });

    await client.createInvite('h1', {
      role: 'Full Contributor',
      canonicalRelation: 'Cousin',
      displayAlias: ' Bea ',
      expiresAt: '2027-01-01',
    });

    expect(fetchMock).toHaveBeenCalledWith(
      '/api/invites',
      expect.objectContaining({
        method: 'POST',
        body: JSON.stringify({
          householdId: 'h1',
          role: 'Full Contributor',
          canonicalRelation: 'Cousin',
          status: 'pending',
          displayAlias: 'Bea',
          expiresAt: '2027-01-01',
        }),
      }),
    );
  });

  it('normalises contributor documents read from the BFF', async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(
        JSON.stringify([
          { id: 'p1', name: 'June', displayAlias: 'Grandma June' },
          { id: 'p2', name: 'Sam', displayAlias: { c1: 'Uncle Sam', c2: 'Sam' } },
          { id: 'p3', name: 'Bea', displayAlias: 42 },
        ]),
        { status: 200, headers: { 'Content-Type': 'application/json' } },
      ),
    );
    const client = new BffClient({ fetchImpl: fetchMock });

    const contributors = await client.listContributors('h1');

    expect(contributors.map((contributor) => contributor.displayAlias)).toEqual([
      { '*': 'Grandma June' },
      { c1: 'Uncle Sam', c2: 'Sam' },
      {},
    ]);
  });

  it('patches item updates including invite status', async () => {
    const fetchMock = vi.fn().mockImplementation(
      async () =>
        new Response(JSON.stringify({ id: 'i1', status: 'revoked' }), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        }),
    );
    const client = new BffClient({ fetchImpl: fetchMock });

    await client.updateHousehold('h1', { name: 'Renamed' });
    await client.updateChronicle('c1', { name: 'Mila Rose', age: '4' });
    await client.updateContributor('p1', { displayAlias: { c1: 'Nana' }, role: 'Observer' });
    await client.updateInviteStatus('i1', 'revoked');

    expect(fetchMock).toHaveBeenNthCalledWith(
      1,
      '/api/households/h1',
      expect.objectContaining({ method: 'PATCH', body: JSON.stringify({ name: 'Renamed' }) }),
    );
    expect(fetchMock).toHaveBeenNthCalledWith(
      2,
      '/api/chronicles/c1',
      expect.objectContaining({
        method: 'PATCH',
        body: JSON.stringify({ name: 'Mila Rose', age: '4' }),
      }),
    );
    expect(fetchMock).toHaveBeenNthCalledWith(
      3,
      '/api/contributors/p1',
      expect.objectContaining({
        method: 'PATCH',
        body: JSON.stringify({ displayAlias: { c1: 'Nana' }, role: 'Observer' }),
      }),
    );
    expect(fetchMock).toHaveBeenNthCalledWith(
      4,
      '/api/invites/i1',
      expect.objectContaining({ method: 'PATCH', body: JSON.stringify({ status: 'revoked' }) }),
    );
  });

  it('lists memories by household with paging and since options', async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify([{ id: 'm1', chronicleId: 'c1' }]), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      }),
    );
    const client = new BffClient({ fetchImpl: fetchMock });

    await client.listMemoriesByHousehold('h 1', {
      limit: 10,
      offset: 5,
      since: '2026-12-01',
    });

    expect(fetchMock).toHaveBeenCalledWith(
      '/api/memories?householdId=h+1&limit=10&offset=5&since=2026-12-01',
      expect.objectContaining({ credentials: 'include' }),
    );
  });

  it('uploads media as multipart form data without forcing a JSON content type', async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(
        JSON.stringify({
          filename: 'voice.mp3',
          size: 4,
          status: 'queued',
          kind: 'voice',
          content_hash: 'hash',
        }),
        { status: 200, headers: { 'Content-Type': 'application/json' } },
      ),
    );
    const client = new BffClient({ fetchImpl: fetchMock });
    const file = new Blob([new Uint8Array([0x49, 0x44, 0x33, 0x00])], { type: 'audio/mpeg' });

    const uploaded = await client.uploadMedia(file, {
      filename: 'voice.mp3',
      memoryId: 'm1',
      chronicleId: 'c1',
      contributorId: 'contrib-1',
      kind: 'voice',
    });

    expect(uploaded.kind).toBe('voice');
    const init = fetchMock.mock.calls[0][1] as RequestInit;
    expect(init.method).toBe('POST');
    expect(init.body).toBeInstanceOf(FormData);
    expect((init.headers as Record<string, string>)['Content-Type']).toBeUndefined();
    const form = init.body as FormData;
    expect(form.get('memory_id')).toBe('m1');
    expect(form.get('chronicle_id')).toBe('c1');
    expect(form.get('kind')).toBe('voice');
  });

  it('claims an invite with a token and display alias', async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(
        JSON.stringify({
          id: 'i1',
          householdId: 'h1',
          role: 'Full Contributor',
          canonicalRelation: 'Cousin',
          displayAlias: 'Nana',
          status: 'claimed',
        }),
        { status: 200, headers: { 'Content-Type': 'application/json' } },
      ),
    );
    const client = new BffClient({ fetchImpl: fetchMock });

    const claimed = await client.claimInvite('FAMILY-123', 'Nana');

    expect(claimed.status).toBe('claimed');
    expect(fetchMock).toHaveBeenCalledWith(
      '/api/invites/claim',
      expect.objectContaining({
        method: 'POST',
        body: JSON.stringify({ token: 'FAMILY-123', displayAlias: 'Nana' }),
      }),
    );
  });

  it('applies an alias through the single review endpoint', async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(
        JSON.stringify({
          id: 'f2',
          type: 'alias',
          reason: 'Alias change requested',
          score: 0.4,
          authorAlias: 'Auntie',
          contentPreview: 'Auntie → Aunt',
          requestedAlias: 'Aunt',
          status: 'approved',
          timestamp: '2026-01-01T00:00:00Z',
        }),
        { status: 200, headers: { 'Content-Type': 'application/json' } },
      ),
    );
    const client = new BffClient({ fetchImpl: fetchMock });

    const updated = await client.applyAlias('flag/2');

    expect(updated.status).toBe('approved');
    expect(fetchMock).toHaveBeenCalledWith(
      '/api/review/alias/flag%2F2/apply',
      expect.objectContaining({ method: 'POST', credentials: 'include' }),
    );
  });

  it('lists, creates and revokes integration grants', async () => {
    const grant = {
      id: 'g1',
      householdId: 'h1',
      chronicleId: 'c1',
      scopes: ['memory.read'],
      clientId: 'Client',
      status: 'active',
      createdAt: '2026-12-29T10:00:00Z',
      revokedAt: null,
      expiresAt: null,
    };
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ grants: [grant], availableScopes: ['memory.read'] }), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        }),
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify(grant), {
          status: 201,
          headers: { 'Content-Type': 'application/json' },
        }),
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ ...grant, status: 'revoked' }), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        }),
      );
    const client = new BffClient({ fetchImpl: fetchMock });

    expect((await client.listIntegrationGrants(true)).grants).toHaveLength(1);
    await client.createIntegrationGrant({
      chronicleId: 'c1',
      scopes: ['memory.read'],
      clientId: 'Client',
    });
    await client.revokeIntegrationGrant('g1');

    expect(fetchMock.mock.calls[0][0]).toBe('/api/v1/grants?includeRevoked=true');
    expect(fetchMock.mock.calls[1][0]).toBe('/api/v1/grants');
    expect(fetchMock.mock.calls[1][1]).toMatchObject({ method: 'POST' });
    expect(fetchMock.mock.calls[2][0]).toBe('/api/v1/grants/g1/revoke');
    expect(fetchMock.mock.calls[2][1]).toMatchObject({ method: 'POST' });
  });
});
