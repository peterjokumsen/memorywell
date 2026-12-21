import { openAppFromShell, stubGuest, stubSession } from '@memorywell/web-lib-e2e';
import { expect, test } from '@playwright/test';

test.describe('shell', () => {
  test('guest sees the landing page with sign-in options', async ({ page }) => {
    await stubGuest(page);
    await page.goto('/');

    await expect(page.getByRole('heading', { name: 'MemoryWell' })).toBeVisible();
    await expect(page.getByRole('link', { name: 'Sign in with Microsoft' })).toBeVisible();
    await expect(page.getByRole('button', { name: 'Continue as Dev Owner' })).toHaveCount(0);
  });

  test('guest visiting a protected route is redirected to the landing page', async ({ page }) => {
    await stubGuest(page);
    await page.goto('/dashboard');

    await expect(page).toHaveURL('/');
  });

  test('production build does not expose the dev owner shortcut', async ({ page }) => {
    await stubGuest(page);
    await page.goto('/');

    await expect(page.getByRole('button', { name: 'Continue as Dev Owner' })).toHaveCount(0);
    await expect(page.getByRole('link', { name: 'Sign in with Microsoft' })).toHaveAttribute(
      'href',
      '/.auth/login/aad?post_login_redirect_uri=/dashboard',
    );
  });

  test('owner sees the full navigation including review and admin', async ({ page }) => {
    await stubSession(page);
    await page.goto('/');

    const nav = page.getByRole('navigation', { name: 'Main navigation' });
    for (const label of ['Dashboard', 'Timeline', 'Capture', 'Prompter', 'Review', 'Admin']) {
      await expect(nav.getByRole('link', { name: label })).toBeVisible();
    }
    await expect(page.locator('.user-badge')).toContainText('E2E Parent');
  });

  test('unknown paths fall back to the landing page', async ({ page }) => {
    await stubGuest(page);
    await page.goto('/does-not-exist');

    await expect(page).toHaveURL('/');
  });

  test('shows the remote-unavailable state when a remote cannot be loaded', async ({ page }) => {
    await stubSession(page);
    await page.route('http://localhost:4202/**', (route) => route.abort());
    await openAppFromShell(page, 'Timeline');

    await expect(page.getByText(/temporarily unavailable/i)).toBeVisible();
  });
});
