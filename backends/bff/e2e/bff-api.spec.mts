import { expect, test, type APIRequestContext } from '@playwright/test';

interface Principal {
  identityProvider: string;
  userId: string;
  userDetails: string;
  userRoles?: string[];
  claims?: Array<{ typ: string; val: string }>;
}

const OWNER: Principal = {
  identityProvider: 'aad',
  userId: 'e2e-owner-1',
  userDetails: 'e2e-owner@example.com',
};
const INVITEE: Principal = {
  identityProvider: 'aad',
  userId: 'e2e-invitee-1',
  userDetails: 'e2e-invitee@example.com',
};
const UNRELATED: Principal = {
  identityProvider: 'aad',
  userId: 'e2e-unrelated-1',
  userDetails: 'e2e-unrelated@example.com',
};
const LEGACY_CLAIMS: Principal = {
  identityProvider: 'aad',
  userId: 'e2e-legacy-1',
  userDetails: 'e2e-legacy@example.com',
  userRoles: ['authenticated', 'Owner'],
  claims: [
    { typ: 'roles', val: 'Owner' },
    { typ: 'householdId', val: 'household-e2e' },
  ],
};
const ALLOWED_ORIGIN = 'https://family.example';

function authHeaders(principal?: Principal): Record<string, string> {
  if (!principal) return {};
  return {
    'x-ms-client-principal': Buffer.from(JSON.stringify(principal)).toString('base64'),
  };
}

async function session(request: APIRequestContext, principal?: Principal) {
  return request.get('/api/session', { headers: authHeaders(principal) });
}

test.describe.configure({ mode: 'serial' });

test.describe('BFF session, bootstrap, membership CRUD API', () => {
  let householdId = '';

  test('fresh session requires explicit setup and ignores legacy claims for unrelated identities', async ({
    request,
  }) => {
    const unauthenticated = await session(request);
    expect(unauthenticated.status()).toBe(401);

    const ownerSession = await session(request, OWNER);
    expect(ownerSession.status()).toBe(200);
    const ownerBody = await ownerSession.json();
    expect(ownerBody.status).toBe('setup_required');
    expect(ownerBody.canInitializeHousehold).toBe(true);
    expect(ownerBody.memberships).toEqual([]);

    const unrelatedSession = await session(request, UNRELATED);
    expect((await unrelatedSession.json()).status).toBe('unassigned');
    const unrelatedHouseholds = await request.get('/api/households', {
      headers: authHeaders(UNRELATED),
    });
    expect(unrelatedHouseholds.status()).toBe(200);
    expect(await unrelatedHouseholds.json()).toEqual([]);
    const unrelatedCreate = await request.post('/api/households', {
      headers: authHeaders(UNRELATED),
      data: { name: 'Not allowed' },
    });
    expect(unrelatedCreate.status()).toBe(403);

    const legacySession = await session(request, LEGACY_CLAIMS);
    expect((await legacySession.json()).status).toBe('unassigned');
    const legacyCreate = await request.post('/api/households', {
      headers: authHeaders(LEGACY_CLAIMS),
      data: { name: 'Claimed owner should fail' },
    });
    expect(legacyCreate.status()).toBe(403);
    const legacyRead = await request.get('/api/chronicles?householdId=household-e2e', {
      headers: authHeaders(LEGACY_CLAIMS),
    });
    expect(legacyRead.status()).toBe(403);
  });

  test('initial owner creates the single household, gains Owner membership, and updates it', async ({
    request,
  }) => {
    const createdResponse = await request.post('/api/households', {
      headers: authHeaders(OWNER),
      data: { id: 'caller-id', createdAt: 'caller-time', name: 'E2E Family' },
    });
    expect(createdResponse.status()).toBe(201);
    const created = await createdResponse.json();
    expect(created.name).toBe('E2E Family');
    expect(created.id).not.toBe('caller-id');
    expect(created.createdAt).not.toBe('caller-time');
    householdId = created.id;

    const readyBody = await (await session(request, OWNER)).json();
    expect(readyBody.status).toBe('ready');
    expect(readyBody.canInitializeHousehold).toBe(false);
    expect(readyBody.memberships).toEqual([
      { householdId: created.id, contributorId: expect.any(String), role: 'Owner' },
    ]);

    const households = await (
      await request.get('/api/households', { headers: authHeaders(OWNER) })
    ).json();
    expect(households.some((household: { id: string }) => household.id === created.id)).toBe(true);

    const secondResponse = await request.post('/api/households', {
      headers: authHeaders(OWNER),
      data: { name: 'Second Family' },
    });
    expect(secondResponse.status()).toBe(409);

    const patchResponse = await request.patch(`/api/households/${created.id}`, {
      headers: authHeaders(OWNER),
      data: { name: 'Updated Family', createdAt: 'overwritten' },
    });
    expect(patchResponse.status()).toBe(200);
    const patched = await patchResponse.json();
    expect(patched.name).toBe('Updated Family');
    expect(patched.createdAt).toBe(created.createdAt);
  });

  test('validates required fields and supports CORS preflight', async ({ request }) => {
    const invalidResponse = await request.post('/api/households', {
      headers: authHeaders(OWNER),
      data: { name: ' ' },
    });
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
    const unauthenticated = await request.get('/api/households');
    expect(unauthenticated.status()).toBe(401);

    const disallowed = await request.fetch('/api/households', {
      method: 'OPTIONS',
      headers: { Origin: 'https://evil.example' },
    });
    expect(disallowed.headers()['access-control-allow-origin']).toBeUndefined();
  });

  test('applies an alias atomically through the review endpoint and denies cross-household reads', async ({
    request,
  }) => {
    const chronicleResponse = await request.post('/api/chronicles', {
      headers: authHeaders(OWNER),
      data: { householdId, name: 'Mila' },
    });
    expect(chronicleResponse.status()).toBe(201);
    const chronicleId = (await chronicleResponse.json()).id;

    const contributorResponse = await request.post('/api/contributors', {
      headers: authHeaders(OWNER),
      data: {
        householdId,
        name: 'Auntie June',
        displayAlias: { [chronicleId]: 'Auntie' },
      },
    });
    expect(contributorResponse.status()).toBe(201);
    const contributor = await contributorResponse.json();

    const flagResponse = await request.post('/api/flags', {
      headers: authHeaders(OWNER),
      data: {
        householdId,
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

    const applyResponse = await request.post(`/api/review/alias/${flag.id}/apply`, {
      headers: authHeaders(OWNER),
    });
    expect(applyResponse.status()).toBe(200);
    const updatedFlag = await applyResponse.json();
    expect(updatedFlag.status).toBe('approved');
    expect(updatedFlag.id).toBe(flag.id);

    const contributorListResponse = await request.get(
      `/api/contributors?householdId=${householdId}`,
      { headers: authHeaders(OWNER) },
    );
    expect(contributorListResponse.status()).toBe(200);
    const contributors = await contributorListResponse.json();
    const updatedContributor = contributors.find(
      (item: { id: string }) => item.id === contributor.id,
    );
    expect(updatedContributor.displayAlias[chronicleId]).toBe('Aunt');

    const historyResponse = await request.get(`/api/alias-history?chronicleId=${chronicleId}`, {
      headers: authHeaders(OWNER),
    });
    expect(historyResponse.status()).toBe(200);
    const histories = await historyResponse.json();
    expect(histories).toHaveLength(1);
    expect(histories[0].sourceFlagId).toBe(flag.id);
    expect(histories[0].previousAlias).toBe('Auntie');
    expect(histories[0].newAlias).toBe('Aunt');

    const otherHousehold = await request.get('/api/contributors?householdId=other-household', {
      headers: authHeaders(OWNER),
    });
    expect(otherHousehold.status()).toBe(403);
  });

  test('issues, claims, and rejects reuse of an invite token while enforcing membership scope', async ({
    request,
  }) => {
    const createdResponse = await request.post('/api/invites', {
      headers: authHeaders(OWNER),
      data: { householdId, role: 'Full Contributor', canonicalRelation: 'Cousin' },
    });
    expect(createdResponse.status()).toBe(201);
    const created = await createdResponse.json();
    expect(created.status).toBe('pending');
    expect(typeof created.token).toBe('string');
    expect(created.token.length).toBeGreaterThan(20);
    expect(created.tokenHash).toBeUndefined();

    const listedResponse = await request.get(`/api/invites?householdId=${householdId}`, {
      headers: authHeaders(OWNER),
    });
    expect(listedResponse.status()).toBe(200);
    const listed = await listedResponse.json();
    expect(listed).toHaveLength(1);
    expect(listed[0].token).toBeUndefined();
    expect(listed[0].tokenHash).toBeUndefined();

    const claimResponse = await request.post('/api/invites/claim', {
      headers: authHeaders(INVITEE),
      data: { token: created.token, displayAlias: 'Nana' },
    });
    expect(claimResponse.status()).toBe(200);
    const claimed = await claimResponse.json();
    expect(claimed.status).toBe('claimed');
    expect(claimed.displayAlias).toBe('Nana');
    expect(claimed.token).toBeUndefined();
    expect(claimed.tokenHash).toBeUndefined();

    const contributorsResponse = await request.get(`/api/contributors?householdId=${householdId}`, {
      headers: authHeaders(OWNER),
    });
    expect(contributorsResponse.status()).toBe(200);
    const contributors = await contributorsResponse.json();
    const inviteeContributor = contributors.find(
      (item: { userId?: string }) => item.userId === 'e2e-invitee-1',
    );
    expect(inviteeContributor.role).toBe('Full Contributor');
    expect(inviteeContributor.displayAlias['*']).toBe('Nana');

    const inviteeSession = await (await session(request, INVITEE)).json();
    expect(inviteeSession.status).toBe('ready');
    expect(inviteeSession.memberships).toEqual([
      { householdId, contributorId: inviteeContributor.id, role: 'Full Contributor' },
    ]);
    const inviteeHouseholds = await request.get('/api/households', {
      headers: authHeaders(INVITEE),
    });
    expect((await inviteeHouseholds.json()).map((item: { id: string }) => item.id)).toContain(
      householdId,
    );
    const inviteeCreate = await request.post('/api/households', {
      headers: authHeaders(INVITEE),
      data: { name: 'Denied extra household' },
    });
    expect(inviteeCreate.status()).toBe(403);

    const reusedResponse = await request.post('/api/invites/claim', {
      headers: authHeaders(INVITEE),
      data: { token: created.token, displayAlias: 'Nana' },
    });
    expect(reusedResponse.status()).toBe(409);
  });

  test('filters chronicles by household, serves OpenAPI, and keeps member state scoped', async ({
    request,
  }) => {
    const createdResponse = await request.post('/api/chronicles', {
      headers: authHeaders(OWNER),
      data: { householdId, name: 'Theo' },
    });
    expect(createdResponse.status()).toBe(201);
    const created = await createdResponse.json();

    const matchingResponse = await request.get(`/api/chronicles?householdId=${householdId}`, {
      headers: authHeaders(OWNER),
    });
    expect(matchingResponse.status()).toBe(200);
    const matching = await matchingResponse.json();
    expect(matching.some((chronicle: { id: string }) => chronicle.id === created.id)).toBe(true);

    const otherResponse = await request.get('/api/chronicles?householdId=other-household', {
      headers: authHeaders(OWNER),
    });
    expect(otherResponse.status()).toBe(403);

    const inviteeResponse = await request.get(`/api/chronicles?householdId=${householdId}`, {
      headers: authHeaders(INVITEE),
    });
    expect(inviteeResponse.status()).toBe(200);

    const openApiResponse = await request.get('/api/openapi.json');
    expect(openApiResponse.status()).toBe(200);
    const openApi = await openApiResponse.json();
    expect(openApi.paths['/api/session'].get).toBeTruthy();
    expect(openApi.paths['/api/households/{id}'].patch).toBeTruthy();
    expect(openApi.paths['/api/invites/claim'].post).toBeTruthy();
    expect(openApi.paths['/api/prompts/generate'].post).toBeTruthy();
    expect(openApi.paths['/api/uploads'].post).toBeTruthy();
    expect(openApi.paths['/api/memories/record'].post).toBeTruthy();
    expect(openApi.paths['/api/health'].get).toBeTruthy();
  });

  test('soft-deletes the household and honours includeDeleted without opening creation again', async ({
    request,
  }) => {
    const deleteResponse = await request.delete(`/api/households/${householdId}`, {
      headers: authHeaders(OWNER),
    });
    expect(deleteResponse.status()).toBe(204);

    const hiddenResponse = await request.get(`/api/households/${householdId}`, {
      headers: authHeaders(OWNER),
    });
    expect(hiddenResponse.status()).toBe(404);

    const includedResponse = await request.get(
      `/api/households/${householdId}?includeDeleted=true`,
      { headers: authHeaders(OWNER) },
    );
    expect(includedResponse.status()).toBe(200);
    expect((await includedResponse.json()).name).toBe('Updated Family');

    const recreate = await request.post('/api/households', {
      headers: authHeaders(OWNER),
      data: { name: 'Replacement' },
    });
    expect(recreate.status()).toBe(409);
  });
});
