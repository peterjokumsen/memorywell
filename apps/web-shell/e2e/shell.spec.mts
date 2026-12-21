import {
  CONTRIBUTOR_PRINCIPAL,
  OBSERVER_PRINCIPAL,
  RECIPIENT_PRINCIPAL,
  openAppFromShell,
  stubGuest,
  stubSession,
} from '@memorywell/web-lib-e2e';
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

  test('full contributor sees contribution links but not owner routes', async ({ page }) => {
    await stubSession(page, CONTRIBUTOR_PRINCIPAL);
    await page.goto('/');

    const nav = page.getByRole('navigation', { name: 'Main navigation' });
    for (const label of ['Dashboard', 'Timeline', 'Capture', 'Prompter']) {
      await expect(nav.getByRole('link', { name: label })).toBeVisible();
    }
    await expect(nav.getByRole('link', { name: 'Review' })).toHaveCount(0);
    await expect(nav.getByRole('link', { name: 'Admin' })).toHaveCount(0);

    await page.goto('/admin');
    await expect(page).toHaveURL('/dashboard');
  });

  test('observer sees read-only links and cannot open contribution routes directly', async ({
    page,
  }) => {
    await stubSession(page, OBSERVER_PRINCIPAL);
    await page.goto('/');

    const nav = page.getByRole('navigation', { name: 'Main navigation' });
    await expect(nav.getByRole('link', { name: 'Dashboard' })).toBeVisible();
    await expect(nav.getByRole('link', { name: 'Timeline' })).toBeVisible();
    await expect(nav.getByRole('link', { name: 'Capture' })).toHaveCount(0);
    await expect(nav.getByRole('link', { name: 'Prompter' })).toHaveCount(0);

    await page.goto('/capture');
    await expect(page).toHaveURL('/dashboard');
  });

  test('recipient is locked out of application navigation and direct routes', async ({ page }) => {
    await stubSession(page, RECIPIENT_PRINCIPAL);

    await page.goto('/dashboard');
    await expect(page).toHaveURL('/locked');
    await expect(page.getByRole('heading', { name: 'This chronicle is locked' })).toBeVisible();
    await expect(page.getByRole('navigation', { name: 'Main navigation' })).toHaveCount(0);

    await page.goto('/capture');
    await expect(page).toHaveURL('/locked');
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

  test('mobile overflow menu supports keyboard open/close and 44px touch targets', async ({
    page,
  }) => {
    await page.setViewportSize({ width: 320, height: 700 });
    await stubSession(page);
    await page.goto('/');
    await expect(page.locator('.user-badge')).toBeVisible();

    const nav = page.getByRole('navigation', { name: 'Main navigation' });
    await expect(nav.locator('.nav-link:visible')).toHaveCount(3);
    const moreButton = nav.getByRole('button', { name: 'More navigation' });
    await expect(moreButton).toHaveAttribute('aria-expanded', 'false');
    await expect(page.locator('#shell-overflow-menu')).toHaveCount(0);

    await moreButton.focus();
    await page.keyboard.press('Enter');
    await expect(moreButton).toHaveAttribute('aria-expanded', 'true');
    const menu = page.locator('#shell-overflow-menu');
    await expect(menu).toBeVisible();
    for (const label of ['Prompter', 'Review', 'Admin']) {
      await expect(menu.getByRole('menuitem', { name: label })).toBeVisible();
    }
    await expect(menu.getByRole('menuitem', { name: 'Prompter' })).toBeFocused();
    await page.keyboard.press('ArrowDown');
    await expect(menu.getByRole('menuitem', { name: 'Review' })).toBeFocused();
    await page.keyboard.press('ArrowDown');
    await expect(menu.getByRole('menuitem', { name: 'Admin' })).toBeFocused();
    await page.keyboard.press('ArrowUp');
    await expect(menu.getByRole('menuitem', { name: 'Review' })).toBeFocused();

    await page.keyboard.press('Escape');
    await expect(moreButton).toHaveAttribute('aria-expanded', 'false');
    await expect(menu).toHaveCount(0);
    await expect(moreButton).toBeFocused();

    await moreButton.click();
    await expect(menu).toBeVisible();
    await page.locator('.nav-overflow-backdrop').click({ position: { x: 5, y: 5 } });
    await expect(menu).toHaveCount(0);

    const targets = page.locator('.nav-link:visible, .nav-more-button, .shell-icon-button');
    for (let index = 0; index < (await targets.count()); index += 1) {
      const box = await targets.nth(index).boundingBox();
      expect(box).not.toBeNull();
      if (!box) continue;
      expect(box.width).toBeGreaterThanOrEqual(44);
      expect(box.height).toBeGreaterThanOrEqual(44);
    }
  });

  test('keyboard focus is visibly indicated', async ({ page }) => {
    await stubSession(page);
    await page.goto('/');
    await expect(page.locator('.user-badge')).toBeVisible();

    await page.keyboard.press('Tab');
    await expect(page.locator('.skip-link')).toBeFocused();
    await page.keyboard.press('Tab');
    await expect(page.getByRole('link', { name: 'MemoryWell home' })).toBeFocused();
    const outline = await page
      .getByRole('link', { name: 'MemoryWell home' })
      .evaluate((element) => {
        const style = getComputedStyle(element);
        return { style: style.outlineStyle, width: parseFloat(style.outlineWidth) };
      });
    expect(outline.style).not.toBe('none');
    expect(outline.width).toBeGreaterThanOrEqual(2);
  });
});
