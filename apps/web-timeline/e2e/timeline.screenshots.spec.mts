import {
  SAMPLE_VARIED_MEMORIES,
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
    await expect(page.getByRole('heading', { name: "Mila's Story" })).toBeVisible();
    await expect(page.getByText('First day at the lake')).toBeVisible();
    await captureScreenshot(page, testInfo, 'web-timeline', 'populated');
  });

  test('populated dark mode', async ({ page }, testInfo) => {
    await page.emulateMedia({ colorScheme: 'dark' });
    await stubSession(page);
    await mockBff(page);
    await openAppFromShell(page, 'Timeline', { viaDashboard: true });
    await expect(page.getByRole('heading', { name: "Mila's Story" })).toBeVisible();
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

  test('varied memories', async ({ page }, testInfo) => {
    await stubSession(page);
    await mockBff(page, { memories: SAMPLE_VARIED_MEMORIES });
    await openAppFromShell(page, 'Timeline', { viaDashboard: true });
    await expect(page.getByText('First numbers')).toBeVisible();
    await expect(page.getByText('Voice 0:42')).toBeVisible();
    await expect(page.getByText('outdoors')).toBeVisible();
    await expect(page.getByText('Autumn adventures')).toBeVisible();
    await captureScreenshot(page, testInfo, 'web-timeline', 'varied-memories');
  });

  test('no match search state', async ({ page }, testInfo) => {
    await stubSession(page);
    await mockBff(page);
    await openAppFromShell(page, 'Timeline', { viaDashboard: true });
    await page.getByPlaceholder('Search by text, alias, or milestone...').fill('no-such-memory');
    await expect(page.getByText('No memories match your filters')).toBeVisible();
    await captureScreenshot(page, testInfo, 'web-timeline', 'no-match');
  });

  test('filters active', async ({ page }, testInfo) => {
    await stubSession(page);
    await mockBff(page, { memories: SAMPLE_VARIED_MEMORIES });
    await openAppFromShell(page, 'Timeline', { viaDashboard: true });
    await page.getByPlaceholder('Search by text, alias, or milestone...').fill('garden');
    await expect(page.getByText('1 of 3 memories match your filters.')).toBeVisible();
    await captureScreenshot(page, testInfo, 'web-timeline', 'filters-active');
  });

  test('error', async ({ page }, testInfo) => {
    await stubSession(page);
    await mockBff(page);
    await mockBffFailure(page, '/api/memories', { status: 404 });
    await openAppFromShell(page, 'Timeline', { viaDashboard: true });
    await expect(page.locator('.mw-error-state')).toBeVisible();
    await captureScreenshot(page, testInfo, 'web-timeline', 'error');
  });

  test('varied memories dark', async ({ page }, testInfo) => {
    await page.emulateMedia({ colorScheme: 'dark' });
    await stubSession(page);
    await mockBff(page, { memories: SAMPLE_VARIED_MEMORIES });
    await openAppFromShell(page, 'Timeline', { viaDashboard: true });
    await expect(page.getByText('First numbers')).toBeVisible();
    await captureScreenshot(page, testInfo, 'web-timeline', 'varied-memories-dark');
  });

  test('error dark', async ({ page }, testInfo) => {
    await page.emulateMedia({ colorScheme: 'dark' });
    await stubSession(page);
    await mockBff(page);
    await mockBffFailure(page, '/api/memories', { status: 404 });
    await openAppFromShell(page, 'Timeline', { viaDashboard: true });
    await expect(page.locator('.mw-error-state')).toBeVisible();
    await captureScreenshot(page, testInfo, 'web-timeline', 'error-dark');
  });
});
