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
    await page.getByRole('tab', { name: /Contributors/ }).click();
    await expect(page.getByText('Grandma June')).toBeVisible();
    await captureScreenshot(page, testInfo, 'web-admin', 'populated');
  });

  test('populated dark mode', async ({ page }, testInfo) => {
    await page.emulateMedia({ colorScheme: 'dark' });
    await stubSession(page);
    await mockBff(page);
    await openAppFromShell(page, 'Admin', { viaDashboard: true });
    await expect(page.getByRole('heading', { name: 'Circle & Administration' })).toBeVisible();
    await page.getByRole('tab', { name: /Contributors/ }).click();
    await expect(page.getByText('Grandma June')).toBeVisible();
    await captureScreenshot(page, testInfo, 'web-admin', 'populated-dark');
  });

  test('empty contributors', async ({ page }, testInfo) => {
    await stubSession(page);
    await mockBff(page, { contributors: [] });
    await openAppFromShell(page, 'Admin', { viaDashboard: true });
    await page.getByRole('tab', { name: /Contributors/ }).click();
    await expect(
      page.getByText('Add a contributor to this household to start sharing memories.'),
    ).toBeVisible();
    await captureScreenshot(page, testInfo, 'web-admin', 'empty-contributors');
  });

  test('invitations section', async ({ page }, testInfo) => {
    await stubSession(page);
    await mockBff(page);
    await openAppFromShell(page, 'Admin', { viaDashboard: true });
    await page.getByRole('tab', { name: /Invitations/ }).click();
    await expect(page.getByRole('list', { name: 'Invitations' })).toBeVisible();
    await captureScreenshot(page, testInfo, 'web-admin', 'invitations');
  });

  test('empty households', async ({ page }, testInfo) => {
    await stubSession(page);
    await mockBff(page, {
      households: [],
      chronicles: [],
      contributors: [],
      invites: [],
      memories: [],
      flags: [],
    });
    await openAppFromShell(page, 'Admin');
    await expect(
      page.getByText('Create a household to start organizing chronicles.'),
    ).toBeVisible();
    await captureScreenshot(page, testInfo, 'web-admin', 'empty-households');
  });

  test('error', async ({ page }, testInfo) => {
    await stubSession(page);
    await mockBff(page);
    await mockBffFailure(page, '/api/contributors', { method: 'GET', status: 503 });
    await openAppFromShell(page, 'Admin', { viaDashboard: true });
    await expect(page.locator('mw-error-state')).toBeVisible();
    await captureScreenshot(page, testInfo, 'web-admin', 'error');
  });

  test('empty contributors dark', async ({ page }, testInfo) => {
    await page.emulateMedia({ colorScheme: 'dark' });
    await stubSession(page);
    await mockBff(page, { contributors: [] });
    await openAppFromShell(page, 'Admin', { viaDashboard: true });
    await expect(page.locator('mw-households-card')).toBeVisible();
    const contributorsTab = page.getByRole('tab', { name: /Contributors/ });
    if ((await contributorsTab.count()) > 0) {
      await contributorsTab.click();
    }
    await expect(
      page.getByText('Add a contributor to this household to start sharing memories.'),
    ).toBeVisible();
    await captureScreenshot(page, testInfo, 'web-admin', 'empty-contributors-dark');
  });

  test('empty households dark', async ({ page }, testInfo) => {
    await page.emulateMedia({ colorScheme: 'dark' });
    await stubSession(page);
    await mockBff(page, {
      households: [],
      chronicles: [],
      contributors: [],
      invites: [],
      memories: [],
      flags: [],
    });
    await openAppFromShell(page, 'Admin');
    await expect(
      page.getByText('Create a household to start organizing chronicles.'),
    ).toBeVisible();
    await captureScreenshot(page, testInfo, 'web-admin', 'empty-households-dark');
  });
});
