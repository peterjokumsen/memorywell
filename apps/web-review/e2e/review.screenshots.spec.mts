import {
  captureScreenshot,
  mockBff,
  mockBffFailure,
  openAppFromShell,
  skipScreenshotsUnlessEnabled,
  stubSession,
} from '@memorywell/web-lib-e2e';
import { expect, test } from '@playwright/test';

test.describe('review screenshots', () => {
  skipScreenshotsUnlessEnabled();

  test('pending', async ({ page }, testInfo) => {
    await stubSession(page);
    await mockBff(page);
    await openAppFromShell(page, 'Review');
    await expect(page.getByRole('heading', { name: 'Owner & Guardian Review' })).toBeVisible();
    await expect(page.getByText('1 pending.')).toBeVisible();
    await captureScreenshot(page, testInfo, 'web-review', 'pending');
  });

  test('pending dark mode', async ({ page }, testInfo) => {
    await page.emulateMedia({ colorScheme: 'dark' });
    await stubSession(page);
    await mockBff(page);
    await openAppFromShell(page, 'Review');
    await expect(page.getByRole('heading', { name: 'Owner & Guardian Review' })).toBeVisible();
    await expect(page.getByText('1 pending.')).toBeVisible();
    await captureScreenshot(page, testInfo, 'web-review', 'pending-dark');
  });

  test('all clear', async ({ page }, testInfo) => {
    await stubSession(page);
    await mockBff(page, { flags: [] });
    await openAppFromShell(page, 'Review');
    await expect(page.getByText('All clear')).toBeVisible();
    await captureScreenshot(page, testInfo, 'web-review', 'all-clear');
  });

  test('error', async ({ page }, testInfo) => {
    await stubSession(page);
    await mockBff(page);
    await mockBffFailure(page, '/api/flags', { method: 'PATCH', status: 500 });
    await openAppFromShell(page, 'Review');
    await page.getByRole('button', { name: 'Approve memory flag from Grandma June' }).click();
    await expect(page.locator('.mw-banner--error')).toBeVisible();
    await captureScreenshot(page, testInfo, 'web-review', 'error');
  });

  test('all clear dark', async ({ page }, testInfo) => {
    await page.emulateMedia({ colorScheme: 'dark' });
    await stubSession(page);
    await mockBff(page, { flags: [] });
    await openAppFromShell(page, 'Review');
    await expect(page.getByText('All clear')).toBeVisible();
    await captureScreenshot(page, testInfo, 'web-review', 'all-clear-dark');
  });

  test('error dark', async ({ page }, testInfo) => {
    await page.emulateMedia({ colorScheme: 'dark' });
    await stubSession(page);
    await mockBff(page);
    await mockBffFailure(page, '/api/flags', { method: 'PATCH', status: 500 });
    await openAppFromShell(page, 'Review');
    await page.getByRole('button', { name: 'Approve memory flag from Grandma June' }).click();
    await expect(page.locator('.mw-banner--error')).toBeVisible();
    await captureScreenshot(page, testInfo, 'web-review', 'error-dark');
  });
});
