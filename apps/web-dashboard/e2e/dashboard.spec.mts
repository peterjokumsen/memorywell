import { mockBff, openAppFromShell, stubSession } from '@memorywell/web-lib-e2e';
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
});
