import {
  SAMPLE_CHRONICLE,
  captureScreenshot,
  mockBff,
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

  test('guest landing dark', async ({ page }, testInfo) => {
    await page.emulateMedia({ colorScheme: 'dark' });
    await stubGuest(page);
    await page.goto('/');
    await expect(page.getByRole('heading', { name: 'MemoryWell' })).toBeVisible();
    await expect(page.getByRole('link', { name: 'Sign in with Microsoft' })).toBeVisible();
    await captureScreenshot(page, testInfo, 'web-shell', 'guest-landing-dark');
  });

  test('signed-in landing', async ({ page }, testInfo) => {
    await stubSession(page);
    await page.goto('/');
    await expect(page.locator('.user-badge')).toContainText('E2E Parent');
    await expect(page.getByRole('link', { name: 'Open Dashboard' })).toBeVisible();
    await captureScreenshot(page, testInfo, 'web-shell', 'signed-in');
  });

  test('signed-in dashboard navigation', async ({ page }, testInfo) => {
    await stubSession(page);
    await mockBff(page);
    await openAppFromShell(page, 'Dashboard');
    await expect(page.getByRole('heading', { name: 'Household & Chronicles' })).toBeVisible();
    await captureScreenshot(page, testInfo, 'web-shell', 'signed-in-dashboard');
  });

  test('signed-in dashboard navigation dark', async ({ page }, testInfo) => {
    await page.emulateMedia({ colorScheme: 'dark' });
    await stubSession(page);
    await mockBff(page);
    await openAppFromShell(page, 'Dashboard');
    await expect(page.getByRole('heading', { name: 'Household & Chronicles' })).toBeVisible();
    await expect(page.getByRole('button', { name: 'Switch to light theme' })).toBeVisible();
    await captureScreenshot(page, testInfo, 'web-shell', 'signed-in-dashboard-dark');
  });

  test('mobile overflow menu', async ({ page }, testInfo) => {
    test.skip(testInfo.project.name !== 'Pixel 7', 'Mobile overflow screenshot is Pixel 7 only.');
    await stubSession(page);
    await mockBff(page);
    await page.goto('/');
    await page.getByRole('button', { name: 'More navigation' }).click();
    await expect(page.getByRole('region', { name: 'More navigation' })).toBeVisible();
    await captureScreenshot(page, testInfo, 'web-shell', 'mobile-overflow-open');
  });

  test('mobile overflow menu dark', async ({ page }, testInfo) => {
    test.skip(testInfo.project.name !== 'Pixel 7', 'Mobile overflow screenshot is Pixel 7 only.');
    await page.emulateMedia({ colorScheme: 'dark' });
    await stubSession(page);
    await mockBff(page);
    await page.goto('/');
    await page.getByRole('button', { name: 'More navigation' }).click();
    await expect(page.getByRole('region', { name: 'More navigation' })).toBeVisible();
    await captureScreenshot(page, testInfo, 'web-shell', 'mobile-overflow-open-dark');
  });

  test('chronicle switcher open', async ({ page }, testInfo) => {
    await stubSession(page);
    await mockBff(page, {
      chronicles: [
        SAMPLE_CHRONICLE,
        {
          ...SAMPLE_CHRONICLE,
          id: 'chronicle-2',
          name: 'Theo',
          age: '1 year',
          memoryCount: 1,
          lastActivity: '2026-12-02',
        },
      ],
    });
    await openAppFromShell(page, 'Dashboard');
    await page.locator('button.chronicle-switch').click();
    await expect(page.getByRole('menuitem', { name: /Theo/ })).toBeVisible();
    await captureScreenshot(page, testInfo, 'web-shell', 'chronicle-switcher-open');
  });

  test('remote unavailable', async ({ page }, testInfo) => {
    await stubSession(page);
    await page.route('http://localhost:4202/**', (route) => route.abort());
    await openAppFromShell(page, 'Timeline');
    await expect(page.getByText('This page could not load')).toBeVisible();
    await captureScreenshot(page, testInfo, 'web-shell', 'remote-unavailable');
  });

  test('remote unavailable dark', async ({ page }, testInfo) => {
    await page.emulateMedia({ colorScheme: 'dark' });
    await stubSession(page);
    await page.route('http://localhost:4202/**', (route) => route.abort());
    await openAppFromShell(page, 'Timeline');
    await expect(page.getByRole('heading', { name: /could not load|unavailable/i })).toBeVisible();
    await captureScreenshot(page, testInfo, 'web-shell', 'remote-unavailable-dark');
  });
});
