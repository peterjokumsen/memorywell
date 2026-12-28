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
    await expect(page.locator('.chat-context')).toContainText('Mila');
    await expect(page.getByText('What is a small moment from this week')).toBeVisible();
    await page.getByPlaceholder('Tell me about...').fill('We went to the zoo.');
    await page.getByRole('button', { name: 'Send' }).click();

    await expect(page.getByText('We went to the zoo.')).toBeVisible();
    await expect(page.getByText('Thank you for sharing that memory.')).toBeVisible();
    await expect(page.getByText('Saved to Mila')).toBeVisible();
    const chatRequest = requests.find(
      (request) => request.method === 'POST' && request.path === '/api/prompts/chat',
    );
    expect(chatRequest?.body).toMatchObject({
      chronicleId: 'chronicle-1',
      contributorId: 'contributor-1',
      message: 'We went to the zoo.',
    });
  });

  test('saves an unsaved reply only after confirmed persistence and avoids duplicate saves', async ({
    page,
  }) => {
    await stubSession(page);
    const { requests } = await mockBff(page);
    let failSave = true;
    await page.route('**/api/prompts/chat', (route) =>
      route.fulfill({ json: { reply: 'That sounds like a lovely afternoon.' } }),
    );
    await page.route('**/api/memories', (route) => {
      if (route.request().method() === 'POST' && failSave) {
        failSave = false;
        return route.fulfill({ status: 500, json: { error: 'Save failed' } });
      }
      return route.fallback();
    });
    await openAppFromShell(page, 'Prompter', { viaDashboard: true });

    await page.getByPlaceholder('Tell me about...').fill('We built a leaf fort.');
    await page.getByRole('button', { name: 'Send' }).click();
    await expect(page.getByText('That sounds like a lovely afternoon.')).toBeVisible();
    await expect(page.getByText('Saved to Mila')).toHaveCount(0);

    await page.getByRole('button', { name: 'Save as memory' }).click();
    await expect(page.locator('.mw-banner--error')).toContainText(
      'Something went wrong on our end. Please try again in a moment.',
    );
    await expect(page.getByText('Saved to Mila')).toHaveCount(0);
    await page.getByRole('button', { name: 'Retry saving memory' }).click();
    await expect(page.getByText('Saved to Mila')).toBeVisible();
    await expect(page.getByRole('button', { name: /Save as memory|Retry saving/ })).toHaveCount(0);
    const saves = requests.filter(
      (request) => request.method === 'POST' && request.path === '/api/memories',
    );
    expect(saves).toHaveLength(1);
    expect(saves[0].body).toMatchObject({
      chronicleId: 'chronicle-1',
      contributorId: 'contributor-1',
      alias: 'Grandma June',
      text: 'We built a leaf fort.',
    });
  });

  test('failed send keeps the draft and retries without duplicating the user message', async ({
    page,
  }) => {
    await stubSession(page);
    await mockBff(page);
    let fail = true;
    await page.route('**/api/prompts/chat', (route) => {
      if (fail) {
        fail = false;
        return route.fulfill({ status: 503, json: { error: 'Unavailable' } });
      }
      return route.fulfill({ json: { reply: 'Here is your reply.', savedMemoryId: 'm1' } });
    });
    await openAppFromShell(page, 'Prompter', { viaDashboard: true });

    await page.getByPlaceholder('Tell me about...').fill('Remember the kite string tangle.');
    await page.getByRole('button', { name: 'Send' }).click();
    await expect(page.locator('.mw-banner--error')).toContainText(
      'Something went wrong on our end. Please try again in a moment.',
    );
    await expect(page.getByPlaceholder('Tell me about...')).toHaveValue(
      'Remember the kite string tangle.',
    );
    await page.getByRole('button', { name: 'Retry sending' }).click();
    await expect(page.getByText('Here is your reply.')).toBeVisible();
    await expect(page.getByText('Remember the kite string tangle.')).toHaveCount(1);
  });

  test('paused cadence suppresses proactive starters but permits a follow-up', async ({ page }) => {
    await stubSession(page);
    await mockBff(page, {
      contributors: [
        {
          id: 'contributor-1',
          householdId: 'household-1',
          name: 'June Hansen',
          canonicalRelation: 'Grandmother',
          displayAlias: { 'chronicle-1': 'Grandma June' },
          role: 'Owner',
          cadence: 'none',
        },
      ],
    });
    await openAppFromShell(page, 'Prompter', { viaDashboard: true });
    await expect(page.getByText('What would you like to reflect on today?')).toBeVisible();
    await expect(page.locator('.starters')).toHaveCount(0);
    await page.getByPlaceholder('Tell me about...').fill('A quiet follow-up.');
    await page.getByRole('button', { name: 'Send' }).click();
    await expect(page.getByText('Thank you for sharing that memory.')).toBeVisible();
  });

  test('chat layout does not overflow at 320px and composer remains reachable above navigation', async ({
    page,
  }) => {
    await page.setViewportSize({ width: 320, height: 640 });
    await stubSession(page);
    await mockBff(page);
    await openAppFromShell(page, 'Prompter', { viaDashboard: true });
    await expect(page.getByRole('heading', { name: 'Prompter Chat' })).toBeVisible();
    await expectNoHorizontalPageOverflow(page);
    const composerBox = await page.locator('.composer button[type="submit"]').boundingBox();
    const navBox = await page.locator('.shell-sidebar').boundingBox();
    expect(composerBox).not.toBeNull();
    expect(navBox).not.toBeNull();
    expect((composerBox as { y: number }).y).toBeGreaterThanOrEqual(0);
    expect((composerBox as { y: number }).y).toBeLessThan((navBox as { y: number }).y);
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
