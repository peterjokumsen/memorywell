import {
  expectNoHorizontalPageOverflow,
  expectNoTechnicalErrorDetails,
  mockBff,
  mockBffFailure,
  stubGuest,
} from '@memorywell/web-lib-e2e';
import { expect, test } from '@playwright/test';

test.describe('invite claim', () => {
  test('guest claims an invite and chooses a display alias', async ({ page }) => {
    await stubGuest(page);
    const { requests } = await mockBff(page);
    await page.goto('/invite');

    await expect(page.getByRole('heading', { name: 'Claim Your Family Invite' })).toBeVisible();
    await page.locator('input[name="code"]').fill('FAMILY-123');
    await page.locator('input[name="displayAlias"]').fill('Nana');
    await page.getByRole('button', { name: 'Join Circle of Care' }).click();

    await expect(page.getByText('Invite claimed! Welcome to the Circle of Care.')).toBeVisible();
    const claimRequest = requests.find(
      (request) => request.method === 'POST' && request.path === '/api/invites/claim',
    );
    expect(claimRequest?.body).toMatchObject({
      token: 'FAMILY-123',
      displayAlias: 'Nana',
    });
  });

  test('missing invite code or alias is rejected without calling the BFF', async ({ page }) => {
    await stubGuest(page);
    const { requests } = await mockBff(page);
    await page.goto('/invite');

    await page.getByRole('button', { name: 'Join Circle of Care' }).click();

    await expect(
      page.getByText('Please enter a valid invite code and display alias.'),
    ).toBeVisible();
    expect(
      requests.some(
        (request) => request.method === 'POST' && request.path === '/api/invites/claim',
      ),
    ).toBe(false);
  });

  test('invite claim layout does not overflow at 320px', async ({ page }) => {
    await page.setViewportSize({ width: 320, height: 800 });
    await stubGuest(page);
    await mockBff(page);
    await page.goto('/invite');
    await expect(page.getByRole('heading', { name: 'Claim Your Family Invite' })).toBeVisible();
    await expectNoHorizontalPageOverflow(page);
  });

  test('claim API failure shows a friendly error without technical details', async ({ page }) => {
    await stubGuest(page);
    await mockBff(page);
    await mockBffFailure(page, '/api/invites/claim', { method: 'POST', status: 409 });
    await page.goto('/invite');

    await page.locator('input[name="code"]').fill('FAMILY-123');
    await page.locator('input[name="displayAlias"]').fill('Nana');
    await page.getByRole('button', { name: 'Join Circle of Care' }).click();

    const banner = page.locator('.mw-banner--error');
    await expect(banner).toContainText(
      'That change conflicts with existing information. Please refresh and try again.',
    );
    await expectNoTechnicalErrorDetails(banner);
  });
});
