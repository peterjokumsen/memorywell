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
    await page.locator('input[name="code"]').fill('FAMILY-123');
    await page.locator('input[name="displayAlias"]').fill('Nana');
    await page.getByRole('button', { name: 'Join Circle of Care' }).click();

    await expect(page).toHaveURL(/\/dashboard$/);
    await expect(page.getByRole('heading', { name: 'Household & Chronicles' })).toBeVisible();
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
    await expect(page.getByRole('link', { name: 'Sign in with Microsoft' })).toHaveAttribute(
      'href',
      '/.auth/login/aad?post_login_redirect_uri=%2Finvite',
    );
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
      'That change conflicts with existing information. Please refresh and try again.',
    );
    await expectNoTechnicalErrorDetails(banner);
  });
});
