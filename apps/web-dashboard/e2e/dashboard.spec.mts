import {
  expectNoHorizontalPageOverflow,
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
    await expect(page.locator('mw-chronicle-card').getByText('Mila')).toBeVisible();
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

  test('empty households shows the onboarding state and creates a household inline', async ({
    page,
  }) => {
    await stubSession(page);
    const { requests } = await mockBff(page, {
      households: [],
      chronicles: [],
      contributors: [],
      invites: [],
      memories: [],
      flags: [],
    });
    await openAppFromShell(page, 'Dashboard');

    await expect(page.getByText('No households yet')).toBeVisible();
    await page.getByRole('button', { name: 'Create household' }).click();
    const dialog = page.getByRole('dialog');
    await dialog.getByLabel('Household name').fill('The New Family');
    await dialog.getByRole('button', { name: 'Create household' }).click();

    await expect(page.getByText('Created household "The New Family".')).toBeVisible();
    await expect(page.getByRole('heading', { name: 'Household & Chronicles' })).toBeVisible();
    await expect(page.locator('.mw-page-subtitle')).toHaveText('The New Family');
    const createRequest = requests.find(
      (request) => request.method === 'POST' && request.path === '/api/households',
    );
    expect(createRequest?.body).toMatchObject({ name: 'The New Family' });
  });

  test('empty chronicles state creates a chronicle for the selected household', async ({
    page,
  }) => {
    await stubSession(page);
    const { requests } = await mockBff(page, { chronicles: [], memories: [] });
    await openAppFromShell(page, 'Dashboard');

    await expect(page.getByText('No chronicles yet')).toBeVisible();
    await page.getByRole('button', { name: 'Create chronicle' }).click();
    const dialog = page.getByRole('dialog');
    await dialog.getByLabel('Chronicle name').fill('Theo');
    await dialog.getByRole('button', { name: 'Create chronicle' }).click();

    await expect(page.getByText('Created chronicle "Theo".')).toBeVisible();
    await expect(page.locator('mw-chronicle-card').filter({ hasText: 'Theo' })).toBeVisible();
    const createRequest = requests.find(
      (request) => request.method === 'POST' && request.path === '/api/chronicles',
    );
    expect(createRequest?.body).toMatchObject({
      householdId: 'household-1',
      name: 'Theo',
    });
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

  test('dashboard layout does not overflow at 320px', async ({ page }) => {
    await page.setViewportSize({ width: 320, height: 800 });
    await stubSession(page);
    await mockBff(page);
    await openAppFromShell(page, 'Dashboard');
    await expect(page.getByRole('heading', { name: 'Household & Chronicles' })).toBeVisible();
    await expectNoHorizontalPageOverflow(page);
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
