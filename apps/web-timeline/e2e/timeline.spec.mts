import { mockBff, openAppFromShell, stubSession } from '@memorywell/web-lib-e2e';
import { expect, test } from '@playwright/test';

test.describe('timeline', () => {
  test('owner sees chronicle memories and can filter them', async ({ page }) => {
    await stubSession(page);
    await mockBff(page);
    await openAppFromShell(page, 'Timeline', { viaDashboard: true });

    await expect(page.getByRole('heading', { name: 'Chronicle Timeline' })).toBeVisible();
    await expect(page.getByText('Memories for Mila')).toBeVisible();
    await expect(page.getByText('First day at the lake')).toBeVisible();
    await expect(page.getByText('Baked cookies together')).toBeVisible();

    await page.getByPlaceholder('Search by text, alias, or milestone...').fill('cookies');

    await expect(page.getByText('Baked cookies together')).toBeVisible();
    await expect(page.getByText('First day at the lake')).toBeHidden();
  });

  test('empty chronicle shows the no-memories state', async ({ page }) => {
    await stubSession(page);
    await mockBff(page, { memories: [] });
    await openAppFromShell(page, 'Timeline', { viaDashboard: true });

    await expect(page.getByText('No memories found')).toBeVisible();
  });
});
