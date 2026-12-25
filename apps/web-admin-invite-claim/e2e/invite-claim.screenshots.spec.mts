import {
  UNASSIGNED_PRINCIPAL,
  captureScreenshot,
  mockBff,
  mockBffFailure,
  sessionBody,
  skipScreenshotsUnlessEnabled,
  stubSession,
} from '@memorywell/web-lib-e2e';
import { expect, test } from '@playwright/test';

test.describe('invite claim screenshots', () => {
  skipScreenshotsUnlessEnabled();

  test('ready', async ({ page }, testInfo) => {
    await stubSession(page, UNASSIGNED_PRINCIPAL);
    await mockBff(page);
    await page.goto('/invite');
    await expect(page.getByRole('heading', { name: 'Claim Your Family Invite' })).toBeVisible();
    await captureScreenshot(page, testInfo, 'web-admin-invite-claim', 'ready');
  });

  test('ready dark mode', async ({ page }, testInfo) => {
    await page.emulateMedia({ colorScheme: 'dark' });
    await stubSession(page, UNASSIGNED_PRINCIPAL);
    await mockBff(page);
    await page.goto('/invite');
    await expect(page.getByRole('heading', { name: 'Claim Your Family Invite' })).toBeVisible();
    await captureScreenshot(page, testInfo, 'web-admin-invite-claim', 'ready-dark');
  });

  test('claimed', async ({ page }, testInfo) => {
    await mockBff(page);
    let claimed = false;
    await page.route('**/api/invites/claim', async (route) => {
      if (route.request().method() === 'POST') claimed = true;
      await route.fallback();
    });
    await page.route('**/api/session', (route) =>
      route.fulfill({
        status: 200,
        json: sessionBody(
          claimed
            ? { ...UNASSIGNED_PRINCIPAL, role: 'Full Contributor', status: 'ready' }
            : UNASSIGNED_PRINCIPAL,
        ),
      }),
    );
    await page.goto('/invite');
    await page.locator('input[name="code"]').fill('FAMILY-123');
    await page.locator('input[name="displayAlias"]').fill('Nana');
    await page.getByRole('button', { name: 'Join Circle of Care' }).click();
    await expect(page).toHaveURL(/\/dashboard$/);
    await expect(page.getByRole('heading', { name: 'Household & Chronicles' })).toBeVisible();
    await captureScreenshot(page, testInfo, 'web-admin-invite-claim', 'claimed');
  });

  test('pending confirmation', async ({ page }, testInfo) => {
    await mockBff(page);
    await stubSession(page, UNASSIGNED_PRINCIPAL);
    let claimedPending = false;
    await page.route('**/api/invites/claim', (route) => {
      claimedPending = true;
      return route.fulfill({
        json: {
          id: 'invite-pending',
          householdId: 'household-1',
          contributorId: 'contributor-1',
          role: 'Full Contributor',
          canonicalRelation: 'Cousin',
          status: 'claimed',
        },
      });
    });
    await page.route('**/api/session', (route) =>
      claimedPending
        ? route.fulfill({ status: 503, json: { detail: 'Unavailable' } })
        : route.fulfill({ status: 200, json: sessionBody(UNASSIGNED_PRINCIPAL) }),
    );
    await page.goto('/invite');
    await page.locator('input[name="code"]').fill('FAMILY-123');
    await page.locator('input[name="displayAlias"]').fill('Nana');
    await page.getByRole('button', { name: 'Join Circle of Care' }).click();
    await expect(page.getByRole('heading', { name: 'Confirm household access' })).toBeVisible();
    await captureScreenshot(page, testInfo, 'web-admin-invite-claim', 'pending-confirmation');
  });

  test('validation', async ({ page }, testInfo) => {
    await stubSession(page, UNASSIGNED_PRINCIPAL);
    await mockBff(page);
    await page.goto('/invite');
    await page.getByRole('button', { name: 'Join Circle of Care' }).click();
    await expect(
      page.getByText('Please enter a valid invite code and display alias.'),
    ).toBeVisible();
    await captureScreenshot(page, testInfo, 'web-admin-invite-claim', 'validation');
  });

  test('error', async ({ page }, testInfo) => {
    await stubSession(page, UNASSIGNED_PRINCIPAL);
    await mockBff(page);
    await mockBffFailure(page, '/api/invites/claim', { method: 'POST', status: 409 });
    await page.goto('/invite');
    await page.locator('input[name="code"]').fill('FAMILY-123');
    await page.locator('input[name="displayAlias"]').fill('Nana');
    await page.getByRole('button', { name: 'Join Circle of Care' }).click();
    await expect(page.locator('.mw-banner--error')).toBeVisible();
    await captureScreenshot(page, testInfo, 'web-admin-invite-claim', 'error');
  });

  test('validation dark', async ({ page }, testInfo) => {
    await page.emulateMedia({ colorScheme: 'dark' });
    await stubSession(page, UNASSIGNED_PRINCIPAL);
    await mockBff(page);
    await page.goto('/invite');
    await page.getByRole('button', { name: 'Join Circle of Care' }).click();
    await expect(
      page.getByText('Please enter a valid invite code and display alias.'),
    ).toBeVisible();
    await captureScreenshot(page, testInfo, 'web-admin-invite-claim', 'validation-dark');
  });

  test('error dark', async ({ page }, testInfo) => {
    await page.emulateMedia({ colorScheme: 'dark' });
    await stubSession(page, UNASSIGNED_PRINCIPAL);
    await mockBff(page);
    await mockBffFailure(page, '/api/invites/claim', { method: 'POST', status: 409 });
    await page.goto('/invite');
    await page.locator('input[name="code"]').fill('FAMILY-123');
    await page.locator('input[name="displayAlias"]').fill('Nana');
    await page.getByRole('button', { name: 'Join Circle of Care' }).click();
    await expect(page.locator('.mw-banner--error')).toBeVisible();
    await captureScreenshot(page, testInfo, 'web-admin-invite-claim', 'error-dark');
  });
});
