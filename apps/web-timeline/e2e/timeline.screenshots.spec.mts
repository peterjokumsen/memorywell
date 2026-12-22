import {
  captureScreenshot,
  mockBff,
  mockBffFailure,
  openAppFromShell,
  skipScreenshotsUnlessEnabled,
  stubSession,
} from '@memorywell/web-lib-e2e';
import { expect, test } from '@playwright/test';

test.describe('timeline screenshots', () => {
  skipScreenshotsUnlessEnabled();

  test('populated', async ({ page }, testInfo) => {
    await stubSession(page);
    await mockBff(page);
    await openAppFromShell(page, 'Timeline', { viaDashboard: true });
    await expect(page.getByRole('heading', { name: 'Chronicle Timeline' })).toBeVisible();
    await expect(page.getByText('First day at the lake')).toBeVisible();
    await captureScreenshot(page, testInfo, 'web-timeline', 'populated');
  });

  test('populated dark mode', async ({ page }, testInfo) => {
    test.skip(testInfo.project.name !== 'Desktop Chrome', 'Dark mode screenshot is desktop-only.');
    await page.emulateMedia({ colorScheme: 'dark' });
    await stubSession(page);
    await mockBff(page);
    await openAppFromShell(page, 'Timeline', { viaDashboard: true });
    await expect(page.getByRole('heading', { name: 'Chronicle Timeline' })).toBeVisible();
    await expect(page.getByText('First day at the lake')).toBeVisible();
    await captureScreenshot(page, testInfo, 'web-timeline', 'populated-dark');
  });

  test('empty', async ({ page }, testInfo) => {
    await stubSession(page);
    await mockBff(page, { memories: [] });
    await openAppFromShell(page, 'Timeline', { viaDashboard: true });
    await expect(page.getByText('No memories found')).toBeVisible();
    await captureScreenshot(page, testInfo, 'web-timeline', 'empty');
  });

  test('error', async ({ page }, testInfo) => {
    await stubSession(page);
    await mockBff(page);
    await mockBffFailure(page, '/api/memories', { status: 404 });
    await openAppFromShell(page, 'Timeline', { viaDashboard: true });
    await expect(page.locator('.mw-banner--error')).toBeVisible();
    await captureScreenshot(page, testInfo, 'web-timeline', 'error');
  });
});
