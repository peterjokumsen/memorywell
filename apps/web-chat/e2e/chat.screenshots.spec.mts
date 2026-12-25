import {
  captureScreenshot,
  mockBff,
  mockBffFailure,
  openAppFromShell,
  skipScreenshotsUnlessEnabled,
  stubSession,
} from '@memorywell/web-lib-e2e';
import { expect, test } from '@playwright/test';

test.describe('chat screenshots', () => {
  skipScreenshotsUnlessEnabled();

  test('ready', async ({ page }, testInfo) => {
    await stubSession(page);
    await mockBff(page);
    await openAppFromShell(page, 'Prompter', { viaDashboard: true });
    await expect(page.getByRole('heading', { name: 'Prompter Chat' })).toBeVisible();
    await expect(page.getByText('What is a small moment from this week')).toBeVisible();
    await captureScreenshot(page, testInfo, 'web-chat', 'ready');
  });

  test('conversation', async ({ page }, testInfo) => {
    await stubSession(page);
    await mockBff(page);
    await openAppFromShell(page, 'Prompter', { viaDashboard: true });
    await page.getByPlaceholder('Tell me about...').fill('We went to the zoo.');
    await page.getByRole('button', { name: 'Send' }).click();
    await expect(page.getByText('Thank you for sharing that memory.')).toBeVisible();
    await captureScreenshot(page, testInfo, 'web-chat', 'conversation');
  });

  test('conversation dark mode', async ({ page }, testInfo) => {
    await page.emulateMedia({ colorScheme: 'dark' });
    await stubSession(page);
    await mockBff(page);
    await openAppFromShell(page, 'Prompter', { viaDashboard: true });
    await page.getByPlaceholder('Tell me about...').fill('We went to the zoo.');
    await page.getByRole('button', { name: 'Send' }).click();
    await expect(page.getByText('Thank you for sharing that memory.')).toBeVisible();
    await captureScreenshot(page, testInfo, 'web-chat', 'conversation-dark');
  });

  test('error', async ({ page }, testInfo) => {
    await stubSession(page);
    await mockBff(page);
    await mockBffFailure(page, '/api/prompts/chat', { method: 'POST', status: 503 });
    await openAppFromShell(page, 'Prompter', { viaDashboard: true });
    await page.getByPlaceholder('Tell me about...').fill('We went to the zoo.');
    await page.getByRole('button', { name: 'Send' }).click();
    await expect(page.locator('.mw-banner--error')).toBeVisible();
    await captureScreenshot(page, testInfo, 'web-chat', 'error');
  });

  test('ready dark', async ({ page }, testInfo) => {
    await page.emulateMedia({ colorScheme: 'dark' });
    await stubSession(page);
    await mockBff(page);
    await openAppFromShell(page, 'Prompter', { viaDashboard: true });
    await expect(page.getByText('What is a small moment from this week')).toBeVisible();
    await captureScreenshot(page, testInfo, 'web-chat', 'ready-dark');
  });

  test('error dark', async ({ page }, testInfo) => {
    await page.emulateMedia({ colorScheme: 'dark' });
    await stubSession(page);
    await mockBff(page);
    await mockBffFailure(page, '/api/prompts/chat', { method: 'POST', status: 503 });
    await openAppFromShell(page, 'Prompter', { viaDashboard: true });
    await page.getByPlaceholder('Tell me about...').fill('We went to the zoo.');
    await page.getByRole('button', { name: 'Send' }).click();
    await expect(page.locator('.mw-banner--error')).toBeVisible();
    await captureScreenshot(page, testInfo, 'web-chat', 'error-dark');
  });
});
