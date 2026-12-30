import {
  captureScreenshot,
  openAppFromShell,
  skipScreenshotsUnlessEnabled,
  stubSession,
} from '@memorywell/web-lib-e2e';
import { expect, test } from '@playwright/test';

async function mockIntegrations(
  page: Parameters<typeof stubSession>[0],
  grants: Array<Record<string, unknown>> = [],
) {
  await stubSession(page);
  await page.route('**/api/v1/grants**', (route) =>
    route.fulfill({
      json: {
        grants,
        availableScopes: ['memory.read', 'memory.write', 'media.read', 'transcript.write'],
        availableClients: ['ai-client-1'],
      },
    }),
  );
  await page.route('**/api/chronicles**', (route) =>
    route.fulfill({
      json: [
        {
          id: 'chronicle-1',
          householdId: 'household-1',
          name: 'Mila',
          age: '3 years',
          avatar: '',
          memoryCount: 2,
          lastActivity: '2026-12-01',
        },
      ],
    }),
  );
}

const SAMPLE_GRANT = {
  id: 'grant-1',
  householdId: 'household-1',
  chronicleId: 'chronicle-1',
  scopes: ['memory.read', 'memory.write'],
  clientId: 'ai-client-1',
  status: 'active',
  createdAt: '2026-12-29T10:00:00Z',
};

test.describe('integration management screenshots', () => {
  skipScreenshotsUnlessEnabled();

  test('ready', async ({ page }, testInfo) => {
    await mockIntegrations(page);
    await openAppFromShell(page, 'Connect AI');
    await expect(page.getByRole('heading', { name: 'Connect your AI' })).toBeVisible();
    await captureScreenshot(page, testInfo, 'web-integrations', 'ready');
  });

  test('ready dark', async ({ page }, testInfo) => {
    await page.emulateMedia({ colorScheme: 'dark' });
    await mockIntegrations(page);
    await openAppFromShell(page, 'Connect AI');
    await expect(page.getByRole('heading', { name: 'Connect your AI' })).toBeVisible();
    await captureScreenshot(page, testInfo, 'web-integrations', 'ready-dark');
  });

  test('active', async ({ page }, testInfo) => {
    await mockIntegrations(page, [SAMPLE_GRANT]);
    await openAppFromShell(page, 'Connect AI');
    await expect(page.getByText('Verified client: ai-client-1')).toBeVisible();
    await captureScreenshot(page, testInfo, 'web-integrations', 'active');
  });

  test('active dark', async ({ page }, testInfo) => {
    await page.emulateMedia({ colorScheme: 'dark' });
    await mockIntegrations(page, [SAMPLE_GRANT]);
    await openAppFromShell(page, 'Connect AI');
    await expect(page.getByText('Verified client: ai-client-1')).toBeVisible();
    await captureScreenshot(page, testInfo, 'web-integrations', 'active-dark');
  });

  test('error', async ({ page }, testInfo) => {
    await stubSession(page);
    await page.route('**/api/v1/grants**', (route) =>
      route.fulfill({ status: 503, json: { detail: 'Unavailable' } }),
    );
    await openAppFromShell(page, 'Connect AI');
    await expect(page.locator('mw-error-state')).toBeVisible();
    await captureScreenshot(page, testInfo, 'web-integrations', 'error');
  });

  test('error dark', async ({ page }, testInfo) => {
    await page.emulateMedia({ colorScheme: 'dark' });
    await stubSession(page);
    await page.route('**/api/v1/grants**', (route) =>
      route.fulfill({ status: 503, json: { detail: 'Unavailable' } }),
    );
    await openAppFromShell(page, 'Connect AI');
    await expect(page.locator('mw-error-state')).toBeVisible();
    await captureScreenshot(page, testInfo, 'web-integrations', 'error-dark');
  });
});
