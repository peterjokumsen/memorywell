import { mockBff, openAppFromShell, stubSession } from '@memorywell/web-lib-e2e';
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
});
