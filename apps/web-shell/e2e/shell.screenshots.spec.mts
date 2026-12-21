import {
  captureScreenshot,
  openAppFromShell,
  skipScreenshotsUnlessEnabled,
  stubGuest,
  stubSession,
} from '@memorywell/web-lib-e2e';
import { expect, test } from '@playwright/test';

test.describe('shell screenshots', () => {
  skipScreenshotsUnlessEnabled();

  test('guest landing', async ({ page }, testInfo) => {
    await stubGuest(page);
    await page.goto('/');
    await expect(page.getByRole('heading', { name: 'MemoryWell' })).toBeVisible();
    await expect(page.getByRole('link', { name: 'Sign in with Microsoft' })).toBeVisible();
    await captureScreenshot(page, testInfo, 'web-shell', 'guest-landing');
  });

  test('signed-in landing', async ({ page }, testInfo) => {
    await stubSession(page);
    await page.goto('/');
    await expect(page.locator('.user-badge')).toContainText('E2E Parent');
    await expect(page.getByRole('link', { name: 'Open Dashboard' })).toBeVisible();
    await captureScreenshot(page, testInfo, 'web-shell', 'signed-in');
  });

  test('remote unavailable', async ({ page }, testInfo) => {
    await stubSession(page);
    await page.route('http://localhost:4202/**', (route) => route.abort());
    await openAppFromShell(page, 'Timeline');
    await expect(page.getByText(/temporarily unavailable/i)).toBeVisible();
    await captureScreenshot(page, testInfo, 'web-shell', 'remote-unavailable');
  });
});
