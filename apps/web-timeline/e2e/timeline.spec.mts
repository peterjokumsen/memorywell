import {
  expectNoHorizontalPageOverflow,
  expectNoTechnicalErrorDetails,
  mockBff,
  mockBffFailure,
  openAppFromShell,
  stubSession,
} from '@memorywell/web-lib-e2e';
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

  test('timeline layout does not overflow at 320px', async ({ page }) => {
    await page.setViewportSize({ width: 320, height: 800 });
    await stubSession(page);
    await mockBff(page);
    await openAppFromShell(page, 'Timeline', { viaDashboard: true });
    await expect(page.getByRole('heading', { name: 'Chronicle Timeline' })).toBeVisible();
    await expectNoHorizontalPageOverflow(page);
  });

  test('memory API failure shows a friendly error without technical details', async ({ page }) => {
    await stubSession(page);
    await mockBff(page);
    await mockBffFailure(page, '/api/memories', { status: 404 });
    await openAppFromShell(page, 'Timeline', { viaDashboard: true });

    const banner = page.locator('.mw-banner--error');
    await expect(banner).toContainText(
      'We could not find what you were looking for. It may have been moved or removed.',
    );
    await expectNoTechnicalErrorDetails(banner);
  });
});
