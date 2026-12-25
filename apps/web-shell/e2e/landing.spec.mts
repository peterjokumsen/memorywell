import { expectNoHorizontalPageOverflow, stubGuest } from '@memorywell/web-lib-e2e';
import { expect, test } from '@playwright/test';

test.describe('public landing', () => {
  test('guest sees keepsake story, invitation path and privacy explanation', async ({ page }) => {
    await stubGuest(page);
    await page.goto('/');

    await expect(page.getByRole('heading', { name: 'MemoryWell' })).toBeVisible();
    await expect(page.getByText('How it works')).toBeVisible();
    await expect(page.getByText('Private by design, shared with care')).toBeVisible();
    await expect(page.getByRole('link', { name: 'Sign in with Microsoft' })).toHaveAttribute(
      'href',
      '/.auth/login/aad?post_login_redirect_uri=/dashboard',
    );
    const invite = page.getByRole('link', { name: 'Have an invitation? Claim it' });
    await expect(invite).toHaveAttribute('href', '/invite');
    await invite.click();
    await expect(page).toHaveURL(/\/invite$/);
  });

  for (const width of [320, 768, 1280]) {
    test(`landing layout is responsive at ${width}px in dark mode`, async ({ page }) => {
      await page.emulateMedia({ colorScheme: 'dark' });
      await page.setViewportSize({ width, height: 900 });
      await stubGuest(page);
      await page.goto('/');
      await expect(page.getByRole('heading', { name: 'MemoryWell' })).toBeVisible();
      await expectNoHorizontalPageOverflow(page);
      await expect(page.getByRole('link', { name: 'Sign in with Microsoft' })).toBeVisible();
      await expect(page.getByRole('link', { name: 'Have an invitation? Claim it' })).toBeVisible();
    });
  }

  test('landing actions are keyboard reachable', async ({ page }) => {
    await stubGuest(page);
    await page.goto('/');
    await page.getByRole('link', { name: 'Sign in with Microsoft' }).focus();
    await expect(page.getByRole('link', { name: 'Sign in with Microsoft' })).toBeFocused();
    await page.keyboard.press('Tab');
    await expect(page.getByRole('link', { name: 'Have an invitation? Claim it' })).toBeFocused();
  });
});
