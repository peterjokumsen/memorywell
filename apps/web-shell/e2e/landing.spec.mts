import { expectNoHorizontalPageOverflow, stubGuest } from '@memorywell/web-lib-e2e';
import { expect, test } from '@playwright/test';

test.describe('public landing', () => {
  test('guest sees keepsake story, invitation path and privacy explanation', async ({ page }) => {
    await stubGuest(page);
    await page.goto('/');

    await expect(page.getByRole('heading', { name: 'MemoryWell' })).toBeVisible();
    await expect(page.getByText('How it works')).toBeVisible();
    await expect(page.getByText('Private by design, shared with care')).toBeVisible();
    const signIn = page.getByRole('link', { name: 'Sign in with Microsoft' });
    await expect(signIn).toHaveAttribute('href', '/');
    await expect(signIn).not.toHaveAttribute('href', /.*\.auth\/.*/);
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

  test('public landing boots without fetching federation metadata and loads session once', async ({
    page,
  }) => {
    let sessionRequests = 0;
    const urls: string[] = [];
    page.on('request', (request) => urls.push(request.url()));
    await page.route('**/api/session', (route) => {
      sessionRequests += 1;
      return route.fulfill({ status: 401, json: { detail: 'Unauthorized' } });
    });

    await page.goto('/');

    await expect(page.getByRole('heading', { name: 'MemoryWell' })).toBeVisible();
    await expect(page.getByRole('link', { name: 'Sign in with Microsoft' })).toBeVisible();
    expect(sessionRequests).toBe(1);
    expect(urls.filter((url) => /federation\.manifest|\/remotes\//.test(url))).toEqual([]);
  });

  test('landing actions are keyboard reachable', async ({ page }) => {
    await stubGuest(page);
    await page.goto('/');
    await page.getByRole('link', { name: 'Sign in with Microsoft' }).focus();
    await expect(page.getByRole('link', { name: 'Sign in with Microsoft' })).toBeFocused();
    await page.keyboard.press('Tab');
    await expect(page.getByRole('link', { name: 'Have an invitation? Claim it' })).toBeFocused();
  });
});
