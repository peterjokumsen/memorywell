import {
  expectNoHorizontalPageOverflow,
  expectNoTechnicalErrorDetails,
  openAppFromShell,
  stubSession,
} from '@memorywell/web-lib-e2e';
import type { Page } from '@playwright/test';
import { expect, test } from '@playwright/test';

const pendingMemoryFlag = {
  id: 'flag-1',
  type: 'memory',
  status: 'pending',
  reason: 'Possible duplicate',
  score: 0.4,
  authorAlias: 'Grandma June',
  contentPreview: 'First day at the lake',
  timestamp: '2026-12-01T10:00:00.000Z',
};

const pendingAliasFlag = {
  id: 'alias-1',
  type: 'alias',
  status: 'pending',
  reason: 'Alias change requested',
  score: 0.4,
  authorAlias: 'Auntie',
  contentPreview: 'Auntie → Aunt',
  requestedAlias: 'Aunt',
  contributorId: 'contributor-1',
  chronicleId: 'chronicle-1',
  householdId: 'household-1',
  timestamp: '2026-12-01T10:00:00.000Z',
};

test.describe('review queue', () => {
  async function openReview(page: Page) {
    await stubSession(page);
    await openAppFromShell(page, 'Review');
  }

  test('owner sees pending flags from the queue', async ({ page }) => {
    await page.route('**/api/flags**', (route) => route.fulfill({ json: [pendingMemoryFlag] }));
    await openReview(page);

    await expect(page.getByRole('heading', { name: 'Owner & Guardian Review' })).toBeVisible();
    await expect(page.getByRole('heading', { name: 'Memory from Grandma June' })).toBeVisible();
    await expect(page.getByText('1 pending.')).toBeVisible();
  });

  test('shows side-by-side duplicate context only when authorized candidate details exist', async ({
    page,
  }) => {
    await page.route('**/api/flags**', (route) =>
      route.fulfill({
        json: [
          {
            ...pendingMemoryFlag,
            duplicateCandidate: {
              id: 'memory-2',
              authorAlias: 'Grandpa Pete',
              date: '2026-11-29',
              text: 'Baked cookies together',
            },
          },
        ],
      }),
    );
    await openReview(page);

    const card = page.locator('mw-review-flag-card');
    await expect(card.getByText('Memory from Grandma June')).toBeVisible();
    await expect(card.getByText('Pending review')).toBeVisible();
    const panel = card.locator('.duplicate-panel');
    await expect(panel.getByText('This memory')).toBeVisible();
    await expect(panel.getByText('Baked cookies together')).toBeVisible();
    await expect(panel.getByText('From Grandpa Pete')).toBeVisible();
    await expect(card.locator('details.technical-details')).not.toHaveAttribute('open', '');
  });

  test('explains missing duplicate context without inventing a match', async ({ page }) => {
    await page.route('**/api/flags**', (route) => route.fulfill({ json: [pendingMemoryFlag] }));
    await openReview(page);

    const panel = page.locator('mw-review-flag-card .duplicate-panel');
    await expect(panel).toContainText('Match details unavailable');
    await expect(panel).toContainText('no match is assumed');
  });

  test('approving a memory flag updates the flag and clears the queue', async ({ page }) => {
    let patchUrl: string | undefined;
    let approvedStatus: string | undefined;
    await page.route('**/api/flags**', (route) => {
      if (route.request().method() === 'PATCH') {
        patchUrl = route.request().url();
        approvedStatus = route.request().postDataJSON()?.status;
        return route.fulfill({ json: { ...pendingMemoryFlag, status: approvedStatus } });
      }
      return route.fulfill({ json: [pendingMemoryFlag] });
    });
    await openReview(page);

    await page.getByRole('button', { name: 'Approve memory flag from Grandma June' }).click();

    await expect(page.getByText('All clear')).toBeVisible();
    expect(patchUrl).toContain('/api/flags/flag-1');
    expect(approvedStatus).toBe('approved');
  });

  test('keeps the card visible with a busy state until the server confirms approval', async ({
    page,
  }) => {
    await page.route('**/api/flags**', async (route) => {
      if (route.request().method() === 'PATCH') {
        await new Promise((resolve) => setTimeout(resolve, 700));
        return route.fulfill({ json: { ...pendingMemoryFlag, status: 'approved' } });
      }
      return route.fulfill({ json: [pendingMemoryFlag] });
    });
    await openReview(page);

    await page.getByRole('button', { name: 'Approve memory flag from Grandma June' }).click();
    await expect(page.getByText('Working…')).toBeVisible();
    await expect(page.locator('mat-card[aria-busy="true"]')).toBeVisible();
    await expect(
      page.getByRole('button', { name: 'Approve memory flag from Grandma June' }),
    ).toBeDisabled();
    await expect(page.getByRole('heading', { name: 'Memory from Grandma June' })).toBeVisible();
    await expect(page.getByText('All clear')).toBeVisible();
  });

  test('distinguishes destructive Hide confirmation from Dismiss confirmation', async ({
    page,
  }) => {
    await page.route('**/api/flags**', (route) => route.fulfill({ json: [pendingMemoryFlag] }));
    await openReview(page);

    await page.getByRole('button', { name: 'Dismiss memory flag from Grandma June' }).click();
    let dialog = page.getByRole('dialog');
    await expect(dialog.getByRole('button', { name: 'Dismiss flag' })).toHaveClass(
      /mw-confirm-default/,
    );
    await expect(dialog.getByText(/without hiding the memory/)).toBeVisible();
    await dialog.getByRole('button', { name: 'Cancel' }).click();

    await page.getByRole('button', { name: 'Hide memory flag from Grandma June' }).click();
    dialog = page.getByRole('dialog');
    await expect(dialog.getByRole('button', { name: 'Hide memory' })).toHaveClass(
      /mw-confirm-danger/,
    );
    await expect(dialog.getByText(/stronger action/)).toBeVisible();
    await dialog.getByRole('button', { name: 'Cancel' }).click();
  });

  test('moves keyboard focus to the next card action and then the queue anchor', async ({
    page,
  }) => {
    const second = {
      ...pendingMemoryFlag,
      id: 'flag-2',
      authorAlias: 'Grandpa Pete',
      contentPreview: 'Second memory',
    };
    await page.route('**/api/flags**', (route) => {
      if (route.request().method() === 'PATCH') {
        return route.fulfill({ json: { ...pendingMemoryFlag, status: 'approved' } });
      }
      return route.fulfill({ json: [pendingMemoryFlag, second] });
    });
    await openReview(page);

    await page.getByRole('button', { name: 'Approve memory flag from Grandma June' }).focus();
    await page.getByRole('button', { name: 'Approve memory flag from Grandma June' }).click();
    await expect(
      page.getByRole('button', { name: 'Approve memory flag from Grandpa Pete' }),
    ).toBeFocused();

    await page.getByRole('button', { name: 'Approve memory flag from Grandpa Pete' }).click();
    await expect(page.getByText('All clear')).toBeVisible();
    await expect(page.locator('.review-focus-anchor')).toBeFocused();
  });

  test('failed approval shows a friendly error and keeps the flag in the queue', async ({
    page,
  }) => {
    await page.route('**/api/flags**', (route) => {
      if (route.request().method() === 'PATCH') {
        return route.fulfill({ status: 500, json: { error: 'Update failed' } });
      }
      return route.fulfill({ json: [pendingMemoryFlag] });
    });
    await openReview(page);

    await page.getByRole('button', { name: 'Approve memory flag from Grandma June' }).click();

    const banner = page.locator('.mw-banner--error');
    await expect(banner).toContainText(
      'Something went wrong on our end. Please try again in a moment.',
    );
    await expectNoTechnicalErrorDetails(banner);
    await expect(
      page.getByRole('button', { name: 'Approve memory flag from Grandma June' }),
    ).toBeVisible();
  });

  test('applying an alias uses the single review endpoint and clears the queue', async ({
    page,
  }) => {
    let applyUrl: string | undefined;
    await page.route('**/api/flags**', (route) => route.fulfill({ json: [pendingAliasFlag] }));
    await page.route('**/api/review/alias/**', (route) => {
      applyUrl = route.request().url();
      return route.fulfill({ json: { ...pendingAliasFlag, status: 'approved' } });
    });
    await openReview(page);

    await page.getByRole('button', { name: 'Apply alias Aunt for Auntie' }).click();

    await expect(page.getByText('All clear')).toBeVisible();
    expect(applyUrl).toContain('/api/review/alias/alias-1/apply');
  });

  test('failed alias apply shows a friendly error and keeps the card', async ({ page }) => {
    await page.route('**/api/flags**', (route) => route.fulfill({ json: [pendingAliasFlag] }));
    await page.route('**/api/review/alias/**', (route) =>
      route.fulfill({ status: 500, json: { error: 'Apply failed' } }),
    );
    await openReview(page);

    await page.getByRole('button', { name: 'Apply alias Aunt for Auntie' }).click();

    const banner = page.locator('.mw-banner--error');
    await expect(banner).toContainText('We could not apply this alias change. Please try again.');
    await expectNoTechnicalErrorDetails(banner);
    await expect(page.getByRole('button', { name: 'Apply alias Aunt for Auntie' })).toBeVisible();
  });

  test('review layout does not overflow at 320px', async ({ page }) => {
    await page.setViewportSize({ width: 320, height: 800 });
    await page.route('**/api/flags**', (route) => route.fulfill({ json: [pendingMemoryFlag] }));
    await openReview(page);
    await expect(page.getByRole('heading', { name: 'Owner & Guardian Review' })).toBeVisible();
    await expectNoHorizontalPageOverflow(page);
  });

  test('empty queue shows the all-clear state', async ({ page }) => {
    await page.route('**/api/flags**', (route) => route.fulfill({ json: [] }));
    await openReview(page);

    await expect(page.getByText('All clear')).toBeVisible();
  });
});
