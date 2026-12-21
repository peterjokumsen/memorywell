import {
  captureScreenshot,
  mockBff,
  mockBffFailure,
  openAppFromShell,
  skipScreenshotsUnlessEnabled,
  stubSession,
} from '@memorywell/web-lib-e2e';
import { expect, test } from '@playwright/test';

test.describe('dashboard screenshots', () => {
  skipScreenshotsUnlessEnabled();

  test('populated', async ({ page }, testInfo) => {
    await stubSession(page);
    await mockBff(page);
    await openAppFromShell(page, 'Dashboard');
    await expect(page.getByRole('heading', { name: 'Household & Chronicles' })).toBeVisible();
    await expect(page.getByText('First day at the lake')).toBeVisible();
    await captureScreenshot(page, testInfo, 'web-dashboard', 'populated');
  });

  test('populated dark mode', async ({ page }, testInfo) => {
    test.skip(testInfo.project.name !== 'Desktop Chrome', 'Dark mode screenshot is desktop-only.');
    await page.emulateMedia({ colorScheme: 'dark' });
    await stubSession(page);
    await mockBff(page);
    await openAppFromShell(page, 'Dashboard');
    await expect(page.getByRole('heading', { name: 'Household & Chronicles' })).toBeVisible();
    await expect(page.getByText('First day at the lake')).toBeVisible();
    await captureScreenshot(page, testInfo, 'web-dashboard', 'populated-dark');
  });

  test('onboarding', async ({ page }, testInfo) => {
    await stubSession(page);
    await mockBff(page, {
      households: [],
      chronicles: [],
      contributors: [],
      invites: [],
      memories: [],
      flags: [],
    });
    await openAppFromShell(page, 'Dashboard');
    await expect(page.getByText('No households yet')).toBeVisible();
    await captureScreenshot(page, testInfo, 'web-dashboard', 'onboarding');
  });

  test('empty chronicles', async ({ page }, testInfo) => {
    await stubSession(page);
    await mockBff(page, { chronicles: [], memories: [] });
    await openAppFromShell(page, 'Dashboard');
    await expect(page.getByText('No chronicles yet')).toBeVisible();
    await captureScreenshot(page, testInfo, 'web-dashboard', 'empty-chronicles');
  });

  test('error', async ({ page }, testInfo) => {
    await stubSession(page);
    await mockBff(page);
    await mockBffFailure(page, '/api/households');
    await openAppFromShell(page, 'Dashboard');
    await expect(page.locator('.mw-banner--error')).toBeVisible();
    await captureScreenshot(page, testInfo, 'web-dashboard', 'error');
  });
});
