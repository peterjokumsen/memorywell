import { stubSession } from '@memorywell/web-lib-e2e';
import { expect, test } from '@playwright/test';

test.describe('shell', () => {
  test('guest sees the landing page with sign-in options', async ({ page }) => {
    await page.route('**/.auth/me', (route) => route.fulfill({ json: { clientPrincipal: null } }));
    await page.goto('/');

    await expect(page.getByRole('heading', { name: 'MemoryWell' })).toBeVisible();
    await expect(page.getByRole('link', { name: 'Sign in with Microsoft' })).toBeVisible();
    await expect(page.getByRole('button', { name: 'Continue as Dev Owner' })).toBeVisible();
  });

  test('guest visiting a protected route is redirected to the landing page', async ({ page }) => {
    await page.route('**/.auth/me', (route) => route.fulfill({ json: { clientPrincipal: null } }));
    await page.goto('/dashboard');

    await expect(page).toHaveURL('/');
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
    await page.route('**/.auth/me', (route) => route.fulfill({ json: { clientPrincipal: null } }));
    await page.goto('/does-not-exist');

    await expect(page).toHaveURL('/');
  });

  test('shows the remote-unavailable state when a remote cannot be loaded', async ({ page }) => {
    await stubSession(page);
    await page.goto('/');
    await expect(page.locator('.user-badge')).toContainText('E2E Parent');

    await page
      .getByRole('navigation', { name: 'Main navigation' })
      .getByRole('link', { name: 'Timeline' })
      .click();

    await expect(page.getByText(/temporarily unavailable/i)).toBeVisible();
  });
});
