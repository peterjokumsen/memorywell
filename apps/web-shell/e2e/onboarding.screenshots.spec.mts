import {
  UNASSIGNED_PRINCIPAL,
  captureScreenshot,
  skipScreenshotsUnlessEnabled,
  stubSession,
  stubSessionError,
} from '@memorywell/web-lib-e2e';
import { expect, test } from '@playwright/test';

test.describe('onboarding screenshots', () => {
  skipScreenshotsUnlessEnabled();

  test('setup required', async ({ page }, testInfo) => {
    await stubSession(page, {
      userId: 'e2e-setup-1',
      userDetails: 'E2E Setup Owner',
      status: 'setup_required',
    });
    await page.goto('/');
    await expect(page.getByRole('heading', { name: 'Set up your household' })).toBeVisible();
    await expect(page.getByText('Name your household')).toBeVisible();
    await captureScreenshot(page, testInfo, 'web-shell', 'onboarding-setup');
  });

  test('setup required dark', async ({ page }, testInfo) => {
    await page.emulateMedia({ colorScheme: 'dark' });
    await stubSession(page, {
      userId: 'e2e-setup-1',
      userDetails: 'E2E Setup Owner',
      status: 'setup_required',
    });
    await page.goto('/');
    await expect(page.getByRole('heading', { name: 'Set up your household' })).toBeVisible();
    await captureScreenshot(page, testInfo, 'web-shell', 'onboarding-setup-dark');
  });

  test('awaiting invitation', async ({ page }, testInfo) => {
    await stubSession(page, UNASSIGNED_PRINCIPAL);
    await page.goto('/');
    await expect(
      page.getByRole('heading', { name: 'Awaiting a household invitation' }),
    ).toBeVisible();
    await captureScreenshot(page, testInfo, 'web-shell', 'onboarding-awaiting-invite');
  });

  test('session unavailable', async ({ page }, testInfo) => {
    await stubSessionError(page);
    await page.goto('/');
    await expect(page.getByRole('heading', { name: 'Session unavailable' })).toBeVisible();
    await captureScreenshot(page, testInfo, 'web-shell', 'onboarding-session-error');
  });
});
