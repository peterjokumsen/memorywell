import {
  expectNoTechnicalErrorDetails,
  mockBff,
  mockBffFailure,
  openAppFromShell,
  stubSession,
} from '@memorywell/web-lib-e2e';
import { expect, test } from '@playwright/test';

test.describe('admin', () => {
  test('owner sees contributors and creates a chronicle', async ({ page }) => {
    await stubSession(page);
    const { requests } = await mockBff(page);
    await openAppFromShell(page, 'Admin', { viaDashboard: true });

    await expect(page.getByRole('heading', { name: 'Circle & Administration' })).toBeVisible();
    await expect(page.getByText('Grandma June (Grandmother) — Owner')).toBeVisible();
    await expect(page.getByText('Uncle Sam (Uncle) — Full Contributor')).toBeVisible();

    await page.locator('input[name="chronicleName"]').fill('Theo');
    await page.getByRole('button', { name: 'Add Chronicle' }).click();

    await expect(page.getByText('Created chronicle "Theo".')).toBeVisible();
    const createRequest = requests.find(
      (request) => request.method === 'POST' && request.path === '/api/chronicles',
    );
    expect(createRequest?.body).toMatchObject({
      householdId: 'household-1',
      name: 'Theo',
    });
  });

  test('empty contributors shows the fallback message', async ({ page }) => {
    await stubSession(page);
    await mockBff(page, { contributors: [] });
    await openAppFromShell(page, 'Admin', { viaDashboard: true });

    await expect(page.getByText('No contributors loaded for the active household.')).toBeVisible();
  });

  test('contributors API failure shows a friendly error without technical details', async ({
    page,
  }) => {
    await stubSession(page);
    await mockBff(page);
    await mockBffFailure(page, '/api/contributors', { method: 'GET', status: 503 });
    await openAppFromShell(page, 'Admin', { viaDashboard: true });

    const banner = page.locator('.mw-banner--error');
    await expect(banner).toContainText(
      'Something went wrong on our end. Please try again in a moment.',
    );
    await expectNoTechnicalErrorDetails(banner);
  });
});
