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

    await expect(page.getByRole('heading', { name: "Mila's Story" })).toBeVisible();
    await expect(page.getByText('Memories for Mila')).toBeVisible();
    await expect(page.getByText('First day at the lake')).toBeVisible();
    await expect(page.getByText('Baked cookies together')).toBeVisible();

    await page.getByPlaceholder('Search by text, alias, or milestone...').fill('cookies');

    await expect(page.getByText('Baked cookies together')).toBeVisible();
    await expect(page.getByText('First day at the lake')).toBeHidden();
  });

  test('groups memories by month and filters by contributor, type and milestone', async ({
    page,
  }) => {
    await stubSession(page);
    await mockBff(page);
    await openAppFromShell(page, 'Timeline', { viaDashboard: true });

    await expect(page.getByRole('heading', { name: 'December 2026' })).toBeVisible();
    await expect(page.getByRole('heading', { name: 'November 2026' })).toBeVisible();
    await expect(page.getByText('Showing 6 memories')).toBeVisible();

    await page.getByRole('combobox', { name: 'Filter by contributor' }).click();
    await page.getByRole('option', { name: 'Uncle Sam' }).click();
    await expect(page.getByText('3 of 6 memories match your filters.')).toBeVisible();
    await expect(page.getByText('Baked cookies together')).toBeVisible();
    await expect(page.getByText('First day at the lake')).toBeHidden();

    await page.getByRole('combobox', { name: 'Filter by memory type' }).click();
    await page.getByRole('option', { name: 'Voice', exact: true }).click();
    await expect(page.getByText('No memories match your filters')).toBeVisible();
    await page.locator('.filter-summary').getByRole('button', { name: 'Clear filters' }).click();
    await expect(page.getByText('Showing 6 memories')).toBeVisible();
    await expect(page.getByText('First day at the lake')).toBeVisible();
  });

  test('milestones are labelled with text and marker, not color alone', async ({ page }) => {
    await stubSession(page);
    await mockBff(page);
    await openAppFromShell(page, 'Timeline', { viaDashboard: true });
    const card = page
      .locator('mw-memory-card')
      .filter({ hasText: 'First day at the lake' })
      .locator('.mw-memory-card');
    await expect(card).toHaveClass(/mw-memory-card--milestone/);
    await expect(card.getByText('Milestone: First steps')).toBeVisible();
    await expect(card.locator('.mw-memory-card__milestone-icon')).toHaveText('✦');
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
    await expect(page.getByRole('heading', { name: "Mila's Story" })).toBeVisible();
    await expectNoHorizontalPageOverflow(page);
  });

  test('memory API failure shows a friendly error without technical details', async ({ page }) => {
    await stubSession(page);
    await mockBff(page);
    await mockBffFailure(page, '/api/memories', { status: 404 });
    await openAppFromShell(page, 'Timeline', { viaDashboard: true });

    const banner = page.locator('.mw-error-state');
    await expect(banner).toContainText(
      'We could not find what you were looking for. It may have been moved or removed.',
    );
    await expectNoTechnicalErrorDetails(banner);
  });
});
