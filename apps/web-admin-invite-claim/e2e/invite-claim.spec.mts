import {
  UNASSIGNED_PRINCIPAL,
  expectNoHorizontalPageOverflow,
  expectNoTechnicalErrorDetails,
  mockBff,
  mockBffFailure,
  sessionBody,
  stubSession,
} from '@memorywell/web-lib-e2e';
import { expect, test } from '@playwright/test';

async function dynamicUnassignedToReadySession(page: import('@playwright/test').Page) {
  let claimed = false;
  await page.route('**/api/invites/claim', async (route) => {
    if (route.request().method() === 'POST') {
      claimed = true;
    }
    await route.fallback();
  });
  await page.route('**/api/session', (route) =>
    route.fulfill({
      status: 200,
      json: sessionBody(
        claimed
          ? {
              ...UNASSIGNED_PRINCIPAL,
              role: 'Full Contributor',
              status: 'ready',
              householdId: 'household-1',
              contributorId: 'contributor-claim',
            }
          : UNASSIGNED_PRINCIPAL,
      ),
    }),
  );
}

test.describe('invite claim', () => {
  test('signed-in unassigned invitee claims an invite and lands on the dashboard', async ({
    page,
  }) => {
    const { requests } = await mockBff(page);
    await stubSession(page, UNASSIGNED_PRINCIPAL);
    await dynamicUnassignedToReadySession(page);
    await page.goto('/invite');

    await expect(page.getByRole('heading', { name: 'Claim Your Family Invite' })).toBeVisible();
    await expect(page.locator('[aria-label="How claiming works"]')).toBeVisible();
    await expect(page.getByText('Ask the household owner for your one-time code')).toBeVisible();
    await page.locator('input[name="code"]').fill('FAMILY-123');
    await page.locator('input[name="displayAlias"]').fill('Nana');
    await page.getByRole('button', { name: 'Join Circle of Care' }).click();

    await expect(page).toHaveURL(/\/dashboard$/);
    await expect(page.getByRole('heading', { name: 'Your Family' })).toBeVisible();
    await expect(page.locator('.user-role')).toContainText('Full Contributor');
    const claimRequest = requests.find(
      (request) => request.method === 'POST' && request.path === '/api/invites/claim',
    );
    expect(claimRequest?.body).toMatchObject({
      token: 'FAMILY-123',
      displayAlias: 'Nana',
    });
  });

  test('signed-out visitor is asked to sign in preserving the return path', async ({ page }) => {
    await mockBff(page);
    await stubSession(page, { ...UNASSIGNED_PRINCIPAL, status: 'unassigned' });
    await page.unroute('**/api/session');
    await page.route('**/api/session', (route) =>
      route.fulfill({ status: 401, json: { detail: 'Unauthorized' } }),
    );
    await page.goto('/invite');

    await expect(
      page.getByRole('heading', { name: 'Sign in to claim your invitation' }),
    ).toBeVisible();
    await expect(page.locator('form')).toHaveCount(0);
    const signIn = page.getByRole('link', { name: 'Sign in with Microsoft' });
    await expect(signIn).toHaveAttribute('href', '/');
    await expect(signIn).not.toHaveAttribute('href', /.*\.auth\/.*/);
  });

  test('missing invite code or alias is rejected without calling the BFF', async ({ page }) => {
    await stubSession(page, UNASSIGNED_PRINCIPAL);
    const { requests } = await mockBff(page);
    await page.goto('/invite');

    await page.getByRole('button', { name: 'Join Circle of Care' }).click();

    await expect(
      page.getByText('Please enter a valid invite code and display alias.'),
    ).toBeVisible();
    expect(
      requests.some(
        (request) => request.method === 'POST' && request.path === '/api/invites/claim',
      ),
    ).toBe(false);
  });

  test('invite claim layout does not overflow at 320px', async ({ page }) => {
    await page.setViewportSize({ width: 320, height: 800 });
    await stubSession(page, UNASSIGNED_PRINCIPAL);
    await mockBff(page);
    await page.goto('/invite');
    await expect(page.getByRole('heading', { name: 'Claim Your Family Invite' })).toBeVisible();
    await expectNoHorizontalPageOverflow(page);
  });

  test('claim API failure shows a friendly error without technical details', async ({ page }) => {
    await stubSession(page, UNASSIGNED_PRINCIPAL);
    await mockBff(page);
    await mockBffFailure(page, '/api/invites/claim', { method: 'POST', status: 409 });
    await page.goto('/invite');

    await page.locator('input[name="code"]').fill('FAMILY-123');
    await page.locator('input[name="displayAlias"]').fill('Nana');
    await page.getByRole('button', { name: 'Join Circle of Care' }).click();

    const banner = page.locator('.mw-banner--error');
    await expect(banner).toContainText(
      'This invitation was already claimed or conflicts with an existing alias.',
    );
    await expectNoTechnicalErrorDetails(banner);
  });

  test('shows actionable expired and rate-limited claim feedback without leaking the code', async ({
    page,
  }) => {
    await stubSession(page, UNASSIGNED_PRINCIPAL);
    await mockBff(page);
    let status = 410;
    await page.route('**/api/invites/claim', (route) =>
      route.fulfill({ status, json: { error: 'Invite unavailable' } }),
    );
    await page.goto('/invite');
    await page.locator('input[name="code"]').fill('FAMILY-SECRET-123');
    await page.locator('input[name="displayAlias"]').fill('Nana');
    await page.getByRole('button', { name: 'Join Circle of Care' }).click();
    await expect(page.locator('.mw-banner--error')).toContainText(
      'This invitation has expired or was revoked. Ask the household owner for a new invitation.',
    );
    await expect(page.locator('body')).not.toContainText('FAMILY-SECRET-123');

    status = 429;
    await page.getByRole('button', { name: 'Join Circle of Care' }).click();
    await expect(page.locator('.mw-banner--error')).toContainText(
      'Too many claim attempts. Wait a minute, then try again.',
    );
    const stored = await page.evaluate(() =>
      JSON.stringify({ local: { ...localStorage }, session: { ...sessionStorage } }),
    );
    expect(stored).not.toContain('FAMILY-SECRET-123');
  });

  test('pending invite confirmation survives session failure and retries only session until exact membership matches', async ({
    page,
  }) => {
    let claimCalls = 0;
    let postClaimSessionCalls = 0;
    await mockBff(page, {
      households: [],
      chronicles: [],
      contributors: [],
      invites: [],
      memories: [],
      flags: [],
    });
    await page.route('**/api/session', (route) => {
      if (claimCalls === 0) {
        return route.fulfill({ status: 200, json: sessionBody(UNASSIGNED_PRINCIPAL) });
      }
      postClaimSessionCalls += 1;
      if (postClaimSessionCalls === 1) {
        return route.fulfill({ status: 503, json: { detail: 'Unavailable' } });
      }
      if (postClaimSessionCalls === 2) {
        return route.fulfill({
          status: 200,
          json: sessionBody({
            ...UNASSIGNED_PRINCIPAL,
            status: 'ready',
            role: 'Observer',
            householdId: 'household-other',
            contributorId: 'contributor-other',
          }),
        });
      }
      return route.fulfill({
        status: 200,
        json: sessionBody({
          ...UNASSIGNED_PRINCIPAL,
          status: 'ready',
          role: 'Full Contributor',
          householdId: 'household-granted',
          contributorId: 'contributor-granted',
        }),
      });
    });
    await page.route('**/api/invites/claim', async (route) => {
      if (route.request().method() !== 'POST') {
        await route.fallback();
        return;
      }
      claimCalls += 1;
      await route.fulfill({
        status: 200,
        json: {
          id: 'invite-pending',
          householdId: 'household-granted',
          contributorId: 'contributor-granted',
          role: 'Full Contributor',
          canonicalRelation: 'Cousin',
          status: 'claimed',
        },
      });
    });

    await page.goto('/invite');
    await page.locator('input[name="code"]').fill('FAMILY-SECRET-123');
    await page.locator('input[name="displayAlias"]').fill('Nana');
    await page.getByRole('button', { name: 'Join Circle of Care' }).click();

    await expect(page).toHaveURL(/\/invite$/);
    await expect(page.getByRole('heading', { name: 'Confirm household access' })).toBeVisible();
    expect(claimCalls).toBe(1);

    await page.getByRole('button', { name: 'Retry session' }).click();
    await expect(page).toHaveURL(/\/invite$/);
    await expect(page.getByRole('heading', { name: 'Confirm household access' })).toBeVisible();
    await expect(page.getByText(/could not confirm access/)).toBeVisible();
    expect(claimCalls).toBe(1);

    await page.getByRole('button', { name: 'Retry session' }).click();
    await expect(page).toHaveURL(/\/dashboard$/);
    await expect(page.locator('.user-role')).toContainText('Full Contributor');
    await expect(page.getByRole('heading', { name: 'Confirm household access' })).toHaveCount(0);
    expect(claimCalls).toBe(1);

    const storedState = await page.evaluate(() =>
      JSON.stringify({
        local: { ...localStorage },
        session: { ...sessionStorage },
        text: document.body.innerText,
      }),
    );
    expect(storedState).not.toContain('FAMILY-SECRET-123');
  });
});
