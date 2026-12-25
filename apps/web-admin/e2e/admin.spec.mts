import {
  expectNoHorizontalPageOverflow,
  expectNoTechnicalErrorDetails,
  mockBff,
  mockBffFailure,
  openAppFromShell,
  stubSession,
} from '@memorywell/web-lib-e2e';
import { expect, test } from '@playwright/test';

test.describe('admin', () => {
  test('owner sees management tabs and creates a chronicle', async ({ page }) => {
    await stubSession(page);
    const { requests } = await mockBff(page);
    await openAppFromShell(page, 'Admin', { viaDashboard: true });

    await expect(page.getByRole('heading', { name: 'Circle & Administration' })).toBeVisible();
    await expect(page.getByRole('tab', { name: /Households/ })).toBeVisible();
    await expect(page.getByRole('tab', { name: /Chronicles/ })).toBeVisible();
    await expect(page.getByRole('tab', { name: /Contributors/ })).toBeVisible();
    await expect(page.getByRole('tab', { name: /Invitations/ })).toBeVisible();

    await page.getByRole('tab', { name: /Contributors/ }).click();
    await expect(page.getByText('Grandma June')).toBeVisible();
    await expect(page.getByText('June Hansen · Grandmother · Monthly')).toBeVisible();
    await expect(page.getByText('Uncle Sam')).toBeVisible();

    await page.getByRole('tab', { name: /Chronicles/ }).click();
    await page.getByRole('button', { name: 'New chronicle' }).click();
    const dialog = page.getByRole('dialog');
    await dialog.getByLabel('Chronicle name').fill('Theo');
    await dialog.getByLabel('Age or stage (optional)').fill('1 year');
    await dialog.getByRole('button', { name: 'Create chronicle' }).click();

    await expect(page.getByText('Created chronicle "Theo".')).toBeVisible();
    await expect(page.getByRole('list', { name: 'Chronicles' }).getByText('Theo')).toBeVisible();
    const createRequest = requests.find(
      (request) => request.method === 'POST' && request.path === '/api/chronicles',
    );
    expect(createRequest?.body).toMatchObject({
      householdId: 'household-1',
      name: 'Theo',
      age: '1 year',
    });
  });

  test('owner edits a household', async ({ page }) => {
    await stubSession(page);
    const { requests } = await mockBff(page);
    await openAppFromShell(page, 'Admin', { viaDashboard: true });

    await page.getByRole('button', { name: 'Edit household The Jokumsen Family' }).click();
    const dialog = page.getByRole('dialog');
    await dialog.getByLabel('Household name').fill('The Jokumsen Home');
    await dialog.getByRole('button', { name: 'Save changes' }).click();

    await expect(page.getByText('Updated household "The Jokumsen Home".')).toBeVisible();
    await expect(page.getByText('The Jokumsen Home').first()).toBeVisible();
    const patchRequest = requests.find(
      (request) => request.method === 'PATCH' && request.path === '/api/households/household-1',
    );
    expect(patchRequest?.body).toMatchObject({ name: 'The Jokumsen Home' });
  });

  test('owner edits a contributor role, alias, and cadence', async ({ page }) => {
    await stubSession(page);
    const { requests } = await mockBff(page);
    await openAppFromShell(page, 'Admin', { viaDashboard: true });
    await page.getByRole('tab', { name: /Contributors/ }).click();

    await page.getByRole('button', { name: 'Edit contributor Grandma June' }).click();
    const dialog = page.getByRole('dialog');
    await dialog.getByLabel('Display alias').fill('Nana');
    await dialog.getByLabel('Role').click();
    await page.getByRole('option', { name: 'Observer' }).click();
    await dialog.getByLabel('Prompt cadence').click();
    await page.getByRole('option', { name: 'Weekly' }).click();
    await dialog.getByRole('button', { name: 'Save changes' }).click();

    await expect(page.getByText('Updated contributor "Nana".')).toBeVisible();
    const list = page.getByRole('list', { name: 'Contributors' });
    await expect(list.getByText('Nana')).toBeVisible();
    await expect(list.getByText('June Hansen · Grandmother · Weekly')).toBeVisible();
    const patchRequest = requests.find(
      (request) => request.method === 'PATCH' && request.path === '/api/contributors/contributor-1',
    );
    expect(patchRequest?.body).toMatchObject({
      displayAlias: { 'chronicle-1': 'Nana' },
      role: 'Observer',
      cadence: 'weekly',
    });
  });

  test('owner adds a contributor', async ({ page }) => {
    await stubSession(page);
    const { requests } = await mockBff(page);
    await openAppFromShell(page, 'Admin', { viaDashboard: true });
    await page.getByRole('tab', { name: /Contributors/ }).click();

    await page.getByRole('button', { name: 'Add contributor' }).click();
    const dialog = page.getByRole('dialog');
    await dialog.getByLabel('Display alias').fill('Aunt Bea');
    await dialog.getByLabel('Full name').fill('Bea Hansen');
    await dialog.getByLabel('Relationship').fill('Aunt');
    await dialog.getByRole('button', { name: 'Add contributor' }).click();

    await expect(page.getByText('Added contributor "Aunt Bea".')).toBeVisible();
    await expect(
      page.getByRole('list', { name: 'Contributors' }).getByText('Aunt Bea'),
    ).toBeVisible();
    const createRequest = requests.find(
      (request) => request.method === 'POST' && request.path === '/api/contributors',
    );
    expect(createRequest?.body).toMatchObject({
      householdId: 'household-1',
      name: 'Bea Hansen',
      canonicalRelation: 'Aunt',
      displayAlias: { 'chronicle-1': 'Aunt Bea' },
      role: 'Full Contributor',
      cadence: 'monthly',
    });
  });

  test('owner creates and revokes an invitation after confirmation', async ({ page }) => {
    await stubSession(page);
    const { requests } = await mockBff(page);
    await openAppFromShell(page, 'Admin', { viaDashboard: true });
    await page.getByRole('tab', { name: /Invitations/ }).click();

    await page.getByRole('button', { name: 'New invitation' }).click();
    const dialog = page.getByRole('dialog');
    await dialog.getByLabel('Relationship').fill('Aunt');
    await dialog.getByLabel('Expiration date (optional)').fill('2027-06-01');
    await dialog.getByRole('button', { name: 'Create invitation' }).click();

    await expect(page.getByText('Created invitation for Aunt.')).toBeVisible();
    const list = page.getByRole('list', { name: 'Invitations' });
    const item = list.locator('li').filter({ hasText: 'Aunt' });
    await expect(item.getByText('Pending')).toBeVisible();
    const createRequest = requests.find(
      (request) => request.method === 'POST' && request.path === '/api/invites',
    );
    expect(createRequest?.body).toMatchObject({
      householdId: 'household-1',
      role: 'Full Contributor',
      canonicalRelation: 'Aunt',
      status: 'pending',
      expiresAt: '2027-06-01',
    });

    await item.getByRole('button', { name: 'Revoke invitation for Aunt' }).click();
    const confirm = page.getByRole('dialog');
    await expect(confirm.getByRole('heading', { name: 'Revoke this invitation?' })).toBeVisible();
    await confirm.getByRole('button', { name: 'Cancel' }).click();
    await expect(item.getByText('Pending')).toBeVisible();
    expect(
      requests.some(
        (request) => request.method === 'PATCH' && request.path === '/api/invites/invite-created',
      ),
    ).toBe(false);

    await item.getByRole('button', { name: 'Revoke invitation for Aunt' }).click();
    await page.getByRole('dialog').getByRole('button', { name: 'Revoke invitation' }).click();

    await expect(page.getByText('Revoked invitation for Aunt.')).toBeVisible();
    await expect(item.getByText('Revoked')).toBeVisible();
    const patchRequest = requests.find(
      (request) => request.method === 'PATCH' && request.path === '/api/invites/invite-created',
    );
    expect(patchRequest?.body).toMatchObject({ status: 'revoked' });
  });

  test('empty contributors shows the fallback message', async ({ page }) => {
    await stubSession(page);
    await mockBff(page, { contributors: [] });
    await openAppFromShell(page, 'Admin', { viaDashboard: true });
    await page.getByRole('tab', { name: /Contributors/ }).click();

    await expect(
      page.getByText('Add a contributor to this household to start sharing memories.'),
    ).toBeVisible();
  });

  test('admin layout does not overflow at 320px', async ({ page }) => {
    await page.setViewportSize({ width: 320, height: 800 });
    await stubSession(page);
    await mockBff(page);
    await openAppFromShell(page, 'Admin', { viaDashboard: true });
    await expect(page.getByRole('heading', { name: 'Circle & Administration' })).toBeVisible();
    for (const tab of [/Households/, /Chronicles/, /Contributors/, /Invitations/]) {
      await page.getByRole('tab', { name: tab }).click();
      await expectNoHorizontalPageOverflow(page);
    }
  });

  test('keyboard users can move between administration tabs', async ({ page }) => {
    await stubSession(page);
    await mockBff(page);
    await openAppFromShell(page, 'Admin', { viaDashboard: true });
    await page.getByRole('tab', { name: /Households/ }).focus();
    await page.keyboard.press('ArrowRight');
    await expect(page.getByRole('tab', { name: /Chronicles/ })).toBeFocused();
    await page.keyboard.press('Enter');
    await expect(page.getByRole('tab', { name: /Chronicles/ })).toHaveAttribute(
      'aria-selected',
      'true',
    );
    await page.keyboard.press('End');
    await expect(page.getByRole('tab', { name: /Invitations/ })).toBeFocused();
    await page.keyboard.press('Enter');
    await expect(page.getByRole('tab', { name: /Invitations/ })).toHaveAttribute(
      'aria-selected',
      'true',
    );
  });

  test('contributors API failure shows a friendly error without technical details', async ({
    page,
  }) => {
    await stubSession(page);
    await mockBff(page);
    await mockBffFailure(page, '/api/contributors', { method: 'GET', status: 503 });
    await openAppFromShell(page, 'Admin', { viaDashboard: true });

    const banner = page.locator('.mw-error-state');
    await expect(banner).toContainText(
      'Something went wrong on our end. Please try again in a moment.',
    );
    await expectNoTechnicalErrorDetails(banner);
  });
});
