import {
  expectNoHorizontalPageOverflow,
  expectNoTechnicalErrorDetails,
  mockBff,
  mockBffFailure,
  openAppFromShell,
  stubSession,
} from '@memorywell/web-lib-e2e';
import { expect, test } from '@playwright/test';

test.describe('prompter chat', () => {
  test('owner sends a message and sees the prompter reply', async ({ page }) => {
    await stubSession(page);
    const { requests } = await mockBff(page);
    await openAppFromShell(page, 'Prompter', { viaDashboard: true });

    await expect(page.getByRole('heading', { name: 'Prompter Chat' })).toBeVisible();
    await expect(page.getByText('What is a small moment from this week')).toBeVisible();
    await page.getByPlaceholder('Tell me about...').fill('We went to the zoo.');
    await page.getByRole('button', { name: 'Send' }).click();

    await expect(page.getByText('We went to the zoo.')).toBeVisible();
    await expect(page.getByText('Thank you for sharing that memory.')).toBeVisible();
    const chatRequest = requests.find(
      (request) => request.method === 'POST' && request.path === '/api/prompts/chat',
    );
    expect(chatRequest?.body).toMatchObject({
      chronicleId: 'chronicle-1',
      contributorId: 'e2e-owner-1',
      message: 'We went to the zoo.',
    });
  });

  test('empty message is ignored', async ({ page }) => {
    await stubSession(page);
    const { requests } = await mockBff(page);
    await openAppFromShell(page, 'Prompter', { viaDashboard: true });

    await page.getByRole('button', { name: 'Send' }).click();

    expect(
      requests.some((request) => request.method === 'POST' && request.path === '/api/prompts/chat'),
    ).toBe(false);
  });

  test('chat layout does not overflow at 320px', async ({ page }) => {
    await page.setViewportSize({ width: 320, height: 800 });
    await stubSession(page);
    await mockBff(page);
    await openAppFromShell(page, 'Prompter', { viaDashboard: true });
    await expect(page.getByRole('heading', { name: 'Prompter Chat' })).toBeVisible();
    await expectNoHorizontalPageOverflow(page);
  });

  test('chat API failure shows a friendly error without technical details', async ({ page }) => {
    await stubSession(page);
    await mockBff(page);
    await mockBffFailure(page, '/api/prompts/chat', { method: 'POST', status: 503 });
    await openAppFromShell(page, 'Prompter', { viaDashboard: true });

    await page.getByPlaceholder('Tell me about...').fill('We went to the zoo.');
    await page.getByRole('button', { name: 'Send' }).click();

    const banner = page.locator('.mw-banner--error');
    await expect(banner).toContainText(
      'Something went wrong on our end. Please try again in a moment.',
    );
    await expectNoTechnicalErrorDetails(banner);
  });
});
