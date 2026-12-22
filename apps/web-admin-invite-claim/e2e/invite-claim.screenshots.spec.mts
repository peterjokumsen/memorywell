import {
  captureScreenshot,
  mockBff,
  mockBffFailure,
  skipScreenshotsUnlessEnabled,
  stubGuest,
} from '@memorywell/web-lib-e2e';
import { expect, test } from '@playwright/test';

test.describe('invite claim screenshots', () => {
  skipScreenshotsUnlessEnabled();

  test('ready', async ({ page }, testInfo) => {
    await stubGuest(page);
    await mockBff(page);
    await page.goto('/invite');
    await expect(page.getByRole('heading', { name: 'Claim Your Family Invite' })).toBeVisible();
    await captureScreenshot(page, testInfo, 'web-admin-invite-claim', 'ready');
  });

  test('ready dark mode', async ({ page }, testInfo) => {
    await page.emulateMedia({ colorScheme: 'dark' });
    await stubGuest(page);
    await mockBff(page);
    await page.goto('/invite');
    await expect(page.getByRole('heading', { name: 'Claim Your Family Invite' })).toBeVisible();
    await captureScreenshot(page, testInfo, 'web-admin-invite-claim', 'ready-dark');
  });

  test('claimed', async ({ page }, testInfo) => {
    await stubGuest(page);
    await mockBff(page);
    await page.goto('/invite');
    await page.locator('input[name="code"]').fill('FAMILY-123');
    await page.locator('input[name="displayAlias"]').fill('Nana');
    await page.getByRole('button', { name: 'Join Circle of Care' }).click();
    await expect(page.getByText('Invite claimed! Welcome to the Circle of Care.')).toBeVisible();
    await captureScreenshot(page, testInfo, 'web-admin-invite-claim', 'claimed');
  });

  test('validation', async ({ page }, testInfo) => {
    await stubGuest(page);
    await mockBff(page);
    await page.goto('/invite');
    await page.getByRole('button', { name: 'Join Circle of Care' }).click();
    await expect(
      page.getByText('Please enter a valid invite code and display alias.'),
    ).toBeVisible();
    await captureScreenshot(page, testInfo, 'web-admin-invite-claim', 'validation');
  });

  test('error', async ({ page }, testInfo) => {
    await stubGuest(page);
    await mockBff(page);
    await mockBffFailure(page, '/api/invites/claim', { method: 'POST', status: 409 });
    await page.goto('/invite');
    await page.locator('input[name="code"]').fill('FAMILY-123');
    await page.locator('input[name="displayAlias"]').fill('Nana');
    await page.getByRole('button', { name: 'Join Circle of Care' }).click();
    await expect(page.locator('.mw-banner--error')).toBeVisible();
    await captureScreenshot(page, testInfo, 'web-admin-invite-claim', 'error');
  });
});
