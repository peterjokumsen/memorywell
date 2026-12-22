import {
  captureScreenshot,
  mockBff,
  mockBffFailure,
  openAppFromShell,
  skipScreenshotsUnlessEnabled,
  stubSession,
} from '@memorywell/web-lib-e2e';
import { expect, test } from '@playwright/test';

test.describe('admin screenshots', () => {
  skipScreenshotsUnlessEnabled();

  test('populated', async ({ page }, testInfo) => {
    await stubSession(page);
    await mockBff(page);
    await openAppFromShell(page, 'Admin', { viaDashboard: true });
    await expect(page.getByRole('heading', { name: 'Circle & Administration' })).toBeVisible();
    await expect(page.getByText('Grandma June')).toBeVisible();
    await captureScreenshot(page, testInfo, 'web-admin', 'populated');
  });

  test('empty contributors', async ({ page }, testInfo) => {
    await stubSession(page);
    await mockBff(page, { contributors: [] });
    await openAppFromShell(page, 'Admin', { viaDashboard: true });
    await expect(
      page.getByText('Add a contributor to this household to start sharing memories.'),
    ).toBeVisible();
    await captureScreenshot(page, testInfo, 'web-admin', 'empty-contributors');
  });

  test('error', async ({ page }, testInfo) => {
    await stubSession(page);
    await mockBff(page);
    await mockBffFailure(page, '/api/contributors', { method: 'GET', status: 503 });
    await openAppFromShell(page, 'Admin', { viaDashboard: true });
    await expect(page.locator('mw-error-state')).toBeVisible();
    await captureScreenshot(page, testInfo, 'web-admin', 'error');
  });
});
