import {
  expectNoTechnicalErrorDetails,
  mockBff,
  mockBffFailure,
  openAppFromShell,
  stubSession,
} from '@memorywell/web-lib-e2e';
import { expect, test } from '@playwright/test';

test.describe('dashboard', () => {
  test('owner sees chronicles, recent activity, and pending review count', async ({ page }) => {
    await stubSession(page);
    await mockBff(page);
    await openAppFromShell(page, 'Dashboard');

    await expect(page.getByRole('heading', { name: 'Household & Chronicles' })).toBeVisible();
    await expect(page.getByText('The Jokumsen Family')).toBeVisible();
    await expect(page.getByText('Mila')).toBeVisible();
    await expect(page.getByText('First day at the lake')).toBeVisible();
    await expect(page.getByRole('link', { name: 'Pending reviews (1)' })).toBeVisible();
  });

  test('show more reveals older recent activity', async ({ page }) => {
    await stubSession(page);
    await mockBff(page);
    await openAppFromShell(page, 'Dashboard');

    await expect(page.getByText('Painted autumn leaves')).toBeVisible();
    await expect(page.getByText('Danced in the kitchen')).toBeHidden();

    await page.getByRole('button', { name: 'Show more' }).click();

    await expect(page.getByText('Danced in the kitchen')).toBeVisible();
  });

  test('empty households shows the onboarding state', async ({ page }) => {
    await stubSession(page);
    await mockBff(page, { households: [], chronicles: [], memories: [], flags: [] });
    await openAppFromShell(page, 'Dashboard');

    await expect(page.getByText('No households yet')).toBeVisible();
  });

  test('household API failure shows a friendly error without technical details', async ({
    page,
  }) => {
    await stubSession(page);
    await mockBff(page);
    await mockBffFailure(page, '/api/households');
    await openAppFromShell(page, 'Dashboard');

    const banner = page.locator('.mw-banner--error');
    await expect(banner).toContainText(
      'Something went wrong on our end. Please try again in a moment.',
    );
    await expectNoTechnicalErrorDetails(banner);
  });

  test('network failure shows a friendly connection error', async ({ page }) => {
    await stubSession(page);
    await page.route('**/api/households**', (route) => route.abort());
    await openAppFromShell(page, 'Dashboard');

    const banner = page.locator('.mw-banner--error');
    await expect(banner).toContainText(
      'We could not reach the service. Please check your connection and try again.',
    );
    await expectNoTechnicalErrorDetails(banner);
  });
});
