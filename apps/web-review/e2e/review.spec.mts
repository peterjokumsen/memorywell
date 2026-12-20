import { stubSession } from '@memorywell/web-lib-e2e';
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

test.describe('review queue', () => {
  async function openReview(page: import('@playwright/test').Page) {
    await stubSession(page);
    await page.goto('/');
    await expect(page.locator('.user-badge')).toContainText('E2E Parent');
    await page
      .getByRole('navigation', { name: 'Main navigation' })
      .getByRole('link', { name: 'Review' })
      .click();
  }

  test('owner sees pending flags from the queue', async ({ page }) => {
    await page.route('**/api/flags**', (route) => route.fulfill({ json: [pendingMemoryFlag] }));
    await openReview(page);

    await expect(page.getByRole('heading', { name: 'Owner & Guardian Review' })).toBeVisible();
    await expect(page.getByText('Grandma June')).toBeVisible();
    await expect(page.getByText('1 pending.')).toBeVisible();
  });

  test('approving a memory flag updates the flag and clears the queue', async ({ page }) => {
    let approvedStatus: string | undefined;
    await page.route('**/api/flags**', (route) => {
      if (route.request().method() === 'PATCH') {
        approvedStatus = route.request().postDataJSON()?.status;
        return route.fulfill({ json: { ...pendingMemoryFlag, status: approvedStatus } });
      }
      return route.fulfill({ json: [pendingMemoryFlag] });
    });
    await openReview(page);

    await page.getByRole('button', { name: 'Approve memory flag from Grandma June' }).click();

    await expect(page.getByText('All clear')).toBeVisible();
    expect(approvedStatus).toBe('approved');
  });

  test('empty queue shows the all-clear state', async ({ page }) => {
    await page.route('**/api/flags**', (route) => route.fulfill({ json: [] }));
    await openReview(page);

    await expect(page.getByText('All clear')).toBeVisible();
  });
});
