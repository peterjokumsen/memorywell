import {
  expectNoHorizontalPageOverflow,
  expectNoTechnicalErrorDetails,
  mockBff,
  mockBffFailure,
  openAppFromShell,
  stubSession,
} from '@memorywell/web-lib-e2e';
import { expect, test } from '@playwright/test';

test.describe('capture', () => {
  test('owner submits a new memory for the active chronicle', async ({ page }) => {
    await stubSession(page);
    const { requests } = await mockBff(page);
    await openAppFromShell(page, 'Capture', { viaDashboard: true });

    await expect(page.getByRole('heading', { name: 'Capture a Memory' })).toBeVisible();
    await page.locator('input[name="alias"]').fill('Nana');
    await page.locator('textarea[name="text"]').fill('We flew kites at the beach.');
    await page.getByRole('button', { name: 'Save Memory' }).click();

    await expect(page.getByText('Memory saved to chronicle.')).toBeVisible();
    await expect(page.locator('textarea[name="text"]')).toHaveValue('');
    const createRequest = requests.find(
      (request) => request.method === 'POST' && request.path === '/api/memories',
    );
    expect(createRequest?.body).toMatchObject({
      chronicleId: 'chronicle-1',
      contributorId: 'e2e-owner-1',
      alias: 'Nana',
      text: 'We flew kites at the beach.',
    });
  });

  test('blank memory is rejected without calling the BFF', async ({ page }) => {
    await stubSession(page);
    const { requests } = await mockBff(page);
    await openAppFromShell(page, 'Capture', { viaDashboard: true });

    await page.getByRole('button', { name: 'Save Memory' }).click();

    await expect(page.getByText('Please enter a valid alias and memory text.')).toBeVisible();
    expect(
      requests.some((request) => request.method === 'POST' && request.path === '/api/memories'),
    ).toBe(false);
  });

  test('capture layout does not overflow at 320px', async ({ page }) => {
    await page.setViewportSize({ width: 320, height: 800 });
    await stubSession(page);
    await mockBff(page);
    await openAppFromShell(page, 'Capture', { viaDashboard: true });
    await expect(page.getByRole('heading', { name: 'Capture a Memory' })).toBeVisible();
    await expectNoHorizontalPageOverflow(page);
  });

  test('saving failure shows a friendly error without technical details', async ({ page }) => {
    await stubSession(page);
    await mockBff(page);
    await mockBffFailure(page, '/api/memories', { method: 'POST', status: 503 });
    await openAppFromShell(page, 'Capture', { viaDashboard: true });

    await page.locator('input[name="alias"]').fill('Nana');
    await page.locator('textarea[name="text"]').fill('We flew kites at the beach.');
    await page.getByRole('button', { name: 'Save Memory' }).click();

    const banner = page.locator('.mw-banner--error');
    await expect(banner).toContainText(
      'Something went wrong on our end. Please try again in a moment.',
    );
    await expectNoTechnicalErrorDetails(banner);
  });
});
