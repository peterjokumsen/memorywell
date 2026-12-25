import {
  captureScreenshot,
  mockBff,
  mockBffFailure,
  openAppFromShell,
  skipScreenshotsUnlessEnabled,
  stubSession,
} from '@memorywell/web-lib-e2e';
import { expect, test } from '@playwright/test';

test.describe('capture screenshots', () => {
  skipScreenshotsUnlessEnabled();

  test('ready', async ({ page }, testInfo) => {
    await stubSession(page);
    await mockBff(page);
    await openAppFromShell(page, 'Capture', { viaDashboard: true });
    await expect(page.getByRole('heading', { name: 'Capture a Memory' })).toBeVisible();
    await captureScreenshot(page, testInfo, 'web-capture', 'ready');
  });

  test('ready dark mode', async ({ page }, testInfo) => {
    await page.emulateMedia({ colorScheme: 'dark' });
    await stubSession(page);
    await mockBff(page);
    await openAppFromShell(page, 'Capture', { viaDashboard: true });
    await expect(page.getByRole('heading', { name: 'Capture a Memory' })).toBeVisible();
    await captureScreenshot(page, testInfo, 'web-capture', 'ready-dark');
  });

  test('saved', async ({ page }, testInfo) => {
    await stubSession(page);
    await mockBff(page);
    await openAppFromShell(page, 'Capture', { viaDashboard: true });
    await page.locator('input[name="alias"]').fill('Nana');
    await page.locator('textarea[name="text"]').fill('We flew kites at the beach.');
    await page.getByRole('button', { name: 'Save Memory' }).click();
    await expect(page.getByText('Memory saved to chronicle.')).toBeVisible();
    await captureScreenshot(page, testInfo, 'web-capture', 'saved');
  });

  test('saved dark mode', async ({ page }, testInfo) => {
    await page.emulateMedia({ colorScheme: 'dark' });
    await stubSession(page);
    await mockBff(page);
    await openAppFromShell(page, 'Capture', { viaDashboard: true });
    await page.locator('input[name="alias"]').fill('Nana');
    await page.locator('textarea[name="text"]').fill('We flew kites at the beach.');
    await page.getByRole('button', { name: 'Save Memory' }).click();
    await expect(page.getByText('Memory saved to chronicle.')).toBeVisible();
    await captureScreenshot(page, testInfo, 'web-capture', 'saved-dark');
  });

  test('validation', async ({ page }, testInfo) => {
    await stubSession(page);
    await mockBff(page);
    await openAppFromShell(page, 'Capture', { viaDashboard: true });
    await page.getByRole('button', { name: 'Save Memory' }).click();
    await expect(page.getByText('Please fix the highlighted fields.')).toBeVisible();
    await expect(page.getByText('Write a few words to save this memory.')).toBeVisible();
    await captureScreenshot(page, testInfo, 'web-capture', 'validation');
  });

  test('error', async ({ page }, testInfo) => {
    await stubSession(page);
    await mockBff(page);
    await mockBffFailure(page, '/api/memories', { method: 'POST', status: 503 });
    await openAppFromShell(page, 'Capture', { viaDashboard: true });
    await page.locator('input[name="alias"]').fill('Nana');
    await page.locator('textarea[name="text"]').fill('We flew kites at the beach.');
    await page.getByRole('button', { name: 'Save Memory' }).click();
    await expect(page.locator('.mw-banner--error')).toBeVisible();
    await captureScreenshot(page, testInfo, 'web-capture', 'error');
  });

  test('validation dark', async ({ page }, testInfo) => {
    await page.emulateMedia({ colorScheme: 'dark' });
    await stubSession(page);
    await mockBff(page);
    await openAppFromShell(page, 'Capture', { viaDashboard: true });
    await page.getByRole('button', { name: 'Save Memory' }).click();
    await expect(page.locator('.mw-banner--error')).toBeVisible();
    await captureScreenshot(page, testInfo, 'web-capture', 'validation-dark');
  });

  test('error dark', async ({ page }, testInfo) => {
    await page.emulateMedia({ colorScheme: 'dark' });
    await stubSession(page);
    await mockBff(page);
    await mockBffFailure(page, '/api/memories', { method: 'POST', status: 503 });
    await openAppFromShell(page, 'Capture', { viaDashboard: true });
    await page.locator('input[name="alias"]').fill('Nana');
    await page.locator('textarea[name="text"]').fill('We flew kites at the beach.');
    await page.getByRole('button', { name: 'Save Memory' }).click();
    await expect(page.locator('.mw-banner--error')).toBeVisible();
    await captureScreenshot(page, testInfo, 'web-capture', 'error-dark');
  });
});
