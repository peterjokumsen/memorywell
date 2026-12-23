import { expect, test } from '@playwright/test';

const OWNER_PRINCIPAL = Buffer.from(
  JSON.stringify({
    identityProvider: 'aad',
    userId: 'e2e-owner-1',
    userDetails: 'e2e-owner@example.com',
    userRoles: ['authenticated', 'Owner'],
  }),
).toString('base64');
const ALLOWED_ORIGIN = 'https://family.example';
const AUTH_HEADERS = { 'x-ms-client-principal': OWNER_PRINCIPAL };

test.describe.configure({ mode: 'serial' });

test.use({ extraHTTPHeaders: AUTH_HEADERS });

test.describe('BFF CRUD API', () => {
  test('creates, updates, soft-deletes, and reads a household', async ({ request }) => {
    const createdResponse = await request.post('/api/households', {
      data: { id: 'caller-id', createdAt: 'caller-time', name: 'E2E Family' },
    });
    expect(createdResponse.status()).toBe(201);
    const created = await createdResponse.json();
    expect(created.name).toBe('E2E Family');
    expect(created.id).not.toBe('caller-id');
    expect(created.createdAt).not.toBe('caller-time');

    const listResponse = await request.get('/api/households');
    expect(listResponse.status()).toBe(200);
    const households = await listResponse.json();
    expect(households.some((household: { id: string }) => household.id === created.id)).toBe(true);

    const patchResponse = await request.patch(`/api/households/${created.id}`, {
      data: { name: 'Updated Family', createdAt: 'overwritten' },
    });
    expect(patchResponse.status()).toBe(200);
    const patched = await patchResponse.json();
    expect(patched.name).toBe('Updated Family');
    expect(patched.createdAt).toBe(created.createdAt);

    const deleteResponse = await request.delete(`/api/households/${created.id}`);
    expect(deleteResponse.status()).toBe(204);

    const hiddenResponse = await request.get(`/api/households/${created.id}`);
    expect(hiddenResponse.status()).toBe(404);

    const includedResponse = await request.get(`/api/households/${created.id}?includeDeleted=true`);
    expect(includedResponse.status()).toBe(200);
    expect((await includedResponse.json()).name).toBe('Updated Family');
  });

  test('validates required fields and supports CORS preflight', async ({ request }) => {
    const invalidResponse = await request.post('/api/households', { data: { name: ' ' } });
    expect(invalidResponse.status()).toBe(400);
    expect(await invalidResponse.text()).toBe('Missing name');

    const optionsResponse = await request.fetch('/api/households', {
      method: 'OPTIONS',
      headers: { Origin: ALLOWED_ORIGIN },
    });
    expect(optionsResponse.status()).toBe(204);
    expect(optionsResponse.headers()['access-control-allow-origin']).toBe(ALLOWED_ORIGIN);
  });

  test('rejects unauthenticated requests and disallowed CORS origins', async ({ request }) => {
    const unauthenticated = await request.get('/api/households', {
      headers: { 'x-ms-client-principal': '' },
    });
    expect(unauthenticated.status()).toBe(401);

    const disallowed = await request.fetch('/api/households', {
      method: 'OPTIONS',
      headers: { Origin: 'https://evil.example' },
    });
    expect(disallowed.headers()['access-control-allow-origin']).toBeUndefined();
  });

  test('applies an alias atomically through the review endpoint', async ({ request }) => {
    const chronicleId = `alias-e2e-chronicle-${Date.now()}`;
    const contributorResponse = await request.post('/api/contributors', {
      data: {
        householdId: 'household-e2e',
        name: 'Auntie June',
        displayAlias: { [chronicleId]: 'Auntie' },
      },
    });
    expect(contributorResponse.status()).toBe(201);
    const contributor = await contributorResponse.json();

    const flagResponse = await request.post('/api/flags', {
      data: {
        householdId: 'household-e2e',
        chronicleId,
        contributorId: contributor.id,
        type: 'alias',
        status: 'pending',
        requestedAlias: 'Aunt',
        reason: 'Alias change requested',
      },
    });
    expect(flagResponse.status()).toBe(201);
    const flag = await flagResponse.json();

    const applyResponse = await request.post(`/api/review/alias/${flag.id}/apply`);
    expect(applyResponse.status()).toBe(200);
    const updatedFlag = await applyResponse.json();
    expect(updatedFlag.status).toBe('approved');
    expect(updatedFlag.id).toBe(flag.id);

    const contributorListResponse = await request.get(
      `/api/contributors?householdId=household-e2e`,
    );
    const contributors = await contributorListResponse.json();
    const updatedContributor = contributors.find(
      (item: { id: string }) => item.id === contributor.id,
    );
    expect(updatedContributor.displayAlias[chronicleId]).toBe('Aunt');

    const historyResponse = await request.get(`/api/alias-history?chronicleId=${chronicleId}`);
    const histories = await historyResponse.json();
    expect(histories).toHaveLength(1);
    expect(histories[0].sourceFlagId).toBe(flag.id);
    expect(histories[0].previousAlias).toBe('Auntie');
    expect(histories[0].newAlias).toBe('Aunt');
  });

  test('issues, claims, and rejects reuse of an invite token', async ({ request }) => {
    const householdId = `invite-e2e-${Date.now()}`;
    const createdResponse = await request.post('/api/invites', {
      data: { householdId, role: 'Full Contributor', canonicalRelation: 'Cousin' },
    });
    expect(createdResponse.status()).toBe(201);
    const created = await createdResponse.json();
    expect(created.status).toBe('pending');
    expect(typeof created.token).toBe('string');
    expect(created.token.length).toBeGreaterThan(20);
    expect(created.tokenHash).toBeUndefined();

    const listedResponse = await request.get(`/api/invites?householdId=${householdId}`);
    expect(listedResponse.status()).toBe(200);
    const listed = await listedResponse.json();
    expect(listed).toHaveLength(1);
    expect(listed[0].token).toBeUndefined();
    expect(listed[0].tokenHash).toBeUndefined();

    const claimResponse = await request.post('/api/invites/claim', {
      data: { token: created.token, displayAlias: 'Nana' },
    });
    expect(claimResponse.status()).toBe(200);
    const claimed = await claimResponse.json();
    expect(claimed.status).toBe('claimed');
    expect(claimed.displayAlias).toBe('Nana');
    expect(claimed.token).toBeUndefined();
    expect(claimed.tokenHash).toBeUndefined();

    const contributorsResponse = await request.get(`/api/contributors?householdId=${householdId}`);
    const contributors = await contributorsResponse.json();
    expect(contributors).toHaveLength(1);
    expect(contributors[0].userId).toBe('e2e-owner-1');
    expect(contributors[0].role).toBe('Full Contributor');
    expect(contributors[0].displayAlias['*']).toBe('Nana');

    const historyResponse = await request.get('/api/alias-history?chronicleId=*');
    const histories = await historyResponse.json();
    expect(
      histories.some((entry: { sourceInviteId: string }) => entry.sourceInviteId === created.id),
    ).toBe(true);

    const reusedResponse = await request.post('/api/invites/claim', {
      data: { token: created.token, displayAlias: 'Nana' },
    });
    expect(reusedResponse.status()).toBe(409);
  });

  test('filters chronicles by household and serves the OpenAPI contract', async ({ request }) => {
    const createdResponse = await request.post('/api/chronicles', {
      data: { householdId: 'household-e2e', name: 'Mila' },
    });
    expect(createdResponse.status()).toBe(201);
    const created = await createdResponse.json();

    const matchingResponse = await request.get('/api/chronicles?householdId=household-e2e');
    expect(matchingResponse.status()).toBe(200);
    const matching = await matchingResponse.json();
    expect(matching.some((chronicle: { id: string }) => chronicle.id === created.id)).toBe(true);

    const otherResponse = await request.get('/api/chronicles?householdId=other-household');
    expect(otherResponse.status()).toBe(200);
    expect(await otherResponse.json()).toEqual([]);

    const openApiResponse = await request.get('/api/openapi.json');
    expect(openApiResponse.status()).toBe(200);
    const openApi = await openApiResponse.json();
    expect(openApi.paths['/api/households/{id}'].patch).toBeTruthy();
    expect(openApi.paths['/api/invites/claim'].post).toBeTruthy();
    expect(openApi.paths['/api/prompts/generate'].post).toBeTruthy();
    expect(openApi.paths['/api/uploads'].post).toBeTruthy();
    expect(openApi.paths['/api/memories/record'].post).toBeTruthy();
    expect(openApi.paths['/api/health'].get).toBeTruthy();
  });
});
