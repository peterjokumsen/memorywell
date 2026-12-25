import {
  FULL_CONTRIBUTOR_PRINCIPAL,
  OBSERVER_PRINCIPAL,
  SAMPLE_CHRONICLE,
  expectNoHorizontalPageOverflow,
  expectNoTechnicalErrorDetails,
  mockBff,
  mockBffFailure,
  openAppFromShell,
  stubSession,
} from '@memorywell/web-lib-e2e';
import { expect, test } from '@playwright/test';

test.describe('dashboard', () => {
  test('owner sees chronicles, recent activity, and pending review count', async ({ page }) => {
    await stubSession(page);
    await mockBff(page);
    await openAppFromShell(page, 'Dashboard');

    await expect(page.getByRole('heading', { name: 'Your Family' })).toBeVisible();
    await expect(page.getByText('The Jokumsen Family')).toBeVisible();
    await expect(page.locator('mw-chronicle-card').getByText('Mila')).toBeVisible();
    await expect(page.getByRole('heading', { name: 'Chronicles', exact: true })).toBeVisible();
    await expect(page.getByRole('heading', { name: 'Recent moments' })).toBeVisible();
    await expect(page.getByRole('link', { name: 'Capture Memory' })).toBeVisible();
    await expect(page.getByRole('link', { name: 'Pending reviews (1)' })).toBeVisible();
    await expect(page.getByRole('button', { name: 'New household' })).toHaveCount(0);
    await expect(page.getByRole('button', { name: 'New chronicle' })).toBeVisible();

    const moment = page.locator('mw-memory-card').first();
    await expect(moment.locator('.mw-memory-card__text')).toHaveText('First day at the lake');
    await expect(moment.locator('.mw-memory-card__author')).toHaveText('Grandma June');
    await expect(moment.locator('.mw-memory-card__meta')).toContainText('Dec 1, 2026');
    const contentBeforeContributor = await moment.evaluate((card) => {
      const text = card.querySelector('.mw-memory-card__text');
      const author = card.querySelector('.mw-memory-card__author');
      return Boolean(
        text &&
        author &&
        (text.compareDocumentPosition(author) & Node.DOCUMENT_POSITION_FOLLOWING) !== 0,
      );
    });
    expect(contentBeforeContributor).toBe(true);
  });

  test('recent moments identify their chronicle and owners use a contextual privacy menu', async ({
    page,
  }) => {
    await stubSession(page);
    const { requests } = await mockBff(page, {
      chronicles: [
        SAMPLE_CHRONICLE,
        {
          ...SAMPLE_CHRONICLE,
          id: 'chronicle-2',
          name: 'Theo',
          age: '1 year',
          memoryCount: 1,
          lastActivity: '2026-12-02',
        },
      ],
      memories: [
        {
          id: 'm1',
          chronicleId: 'chronicle-1',
          authorName: 'June Hansen',
          authorAlias: 'Grandma June',
          authorRelation: 'Grandmother',
          date: '2026-12-01',
          text: 'First day at the lake',
        },
        {
          id: 'm2',
          chronicleId: 'chronicle-2',
          authorName: 'Sam Jokumsen',
          authorAlias: 'Uncle Sam',
          authorRelation: 'Uncle',
          date: '2026-12-02',
          text: 'First smile for Theo',
        },
      ],
    });
    await openAppFromShell(page, 'Dashboard');

    const activity = page.locator('mw-recent-activity-feed');
    await expect(activity).toContainText('For Mila');
    await expect(activity).toContainText('For Theo');
    await expect(page.getByText('First smile for Theo')).toBeVisible();
    await expect(activity.getByRole('button', { name: 'Mark private' })).toHaveCount(0);

    const trigger = activity
      .getByRole('button', { name: 'Memory actions for Grandma June' })
      .first();
    await trigger.click();
    await expect(page.getByRole('menu')).toContainText('Visibility: Shared with family');
    await page.getByRole('menuitem', { name: 'Mark private' }).click();
    await expect(page.getByText('Memory marked private.')).toBeVisible();
    const patch = requests.find(
      (request) => request.method === 'PATCH' && request.path === '/api/memories/m1',
    );
    expect(patch?.body).toMatchObject({ isPrivate: true });
    await trigger.click();
    await expect(page.getByRole('menu')).toContainText('Visibility: Private');
    await expect(page.getByRole('menuitem', { name: 'Make public' })).toBeVisible();
  });

  test('shows a single contextual Prompter affordance for contributors', async ({ page }) => {
    await stubSession(page, FULL_CONTRIBUTOR_PRINCIPAL);
    await mockBff(page);
    await openAppFromShell(page, 'Dashboard');

    await expect(page.getByRole('link', { name: 'Ask Prompter' })).toHaveCount(1);
    const id = await page
      .getByRole('link', { name: 'Ask Prompter' })
      .evaluate((element) => element.closest('mw-recent-activity-feed') !== null);
    expect(id).toBe(true);
  });

  test('multiple chronicles wrap from stacked mobile to a desktop grid', async ({ page }) => {
    await stubSession(page);
    await mockBff(page, {
      chronicles: [
        SAMPLE_CHRONICLE,
        {
          ...SAMPLE_CHRONICLE,
          id: 'chronicle-2',
          name: 'Theo',
          age: '1 year',
          memoryCount: 1,
          lastActivity: '2026-12-02',
        },
      ],
    });
    await openAppFromShell(page, 'Dashboard');
    const cards = page.locator('mw-chronicle-card');
    await expect(cards).toHaveCount(2);

    await page.setViewportSize({ width: 320, height: 800 });
    await expect(cards.nth(0)).toBeVisible();
    await expect(cards.nth(1)).toBeVisible();
    await expectNoHorizontalPageOverflow(page);
    const stacked = await cards.evaluateAll((elements) =>
      elements.map((element) => element.getBoundingClientRect().toJSON()),
    );
    expect(stacked[1].top).toBeGreaterThanOrEqual(stacked[0].bottom);

    await page.setViewportSize({ width: 1280, height: 900 });
    await expectNoHorizontalPageOverflow(page);
    const sideBySide = await cards.evaluateAll((elements) =>
      elements.map((element) => element.getBoundingClientRect().toJSON()),
    );
    expect(sideBySide[1].left).toBeGreaterThanOrEqual(sideBySide[0].right);
  });

  test('show more reveals older recent activity', async ({ page }) => {
    await stubSession(page);
    await mockBff(page);
    await openAppFromShell(page, 'Dashboard');

    await expect(page.getByText('Painted autumn leaves')).toBeVisible();
    await expect(page.getByText('Danced in the kitchen')).toBeHidden();

    await page.getByRole('button', { name: 'Show more' }).click();

    await expect(page.getByText('Danced in the kitchen')).toBeVisible();
  });

  test('empty households shows guided invite and refresh actions without create authority', async ({
    page,
  }) => {
    await stubSession(page);
    await mockBff(page, {
      households: [],
      chronicles: [],
      contributors: [],
      invites: [],
      memories: [],
      flags: [],
    });
    await openAppFromShell(page, 'Dashboard');

    await expect(page.getByText('No household linked yet')).toBeVisible();
    await expect(page.getByRole('link', { name: 'Claim an invitation' })).toHaveAttribute(
      'href',
      '/invite',
    );
    await expect(page.getByRole('button', { name: 'Refresh session' })).toBeVisible();
    await expect(page.getByRole('button', { name: 'Create household' })).toHaveCount(0);
    await expect(page.getByRole('button', { name: 'New household' })).toHaveCount(0);
  });

  test('empty chronicles state creates a chronicle for the selected household', async ({
    page,
  }) => {
    await stubSession(page);
    const { requests } = await mockBff(page, { chronicles: [], memories: [] });
    await openAppFromShell(page, 'Dashboard');

    await expect(page.getByText('No chronicles yet')).toBeVisible();
    await page.getByRole('button', { name: 'Create chronicle' }).click();
    const dialog = page.getByRole('dialog');
    await dialog.getByLabel('Chronicle name').fill('Theo');
    await dialog.getByRole('button', { name: 'Create chronicle' }).click();

    await expect(page.getByText('Created chronicle "Theo".')).toBeVisible();
    await expect(page.locator('mw-chronicle-card').filter({ hasText: 'Theo' })).toBeVisible();
    const createRequest = requests.find(
      (request) => request.method === 'POST' && request.path === '/api/chronicles',
    );
    expect(createRequest?.body).toMatchObject({
      householdId: 'household-1',
      name: 'Theo',
    });
  });

  test('household API failure shows a friendly error without technical details', async ({
    page,
  }) => {
    await stubSession(page);
    await mockBff(page);
    await mockBffFailure(page, '/api/households');
    await openAppFromShell(page, 'Dashboard');

    const banner = page.locator('.mw-error-state');
    await expect(banner).toContainText(
      'Something went wrong on our end. Please try again in a moment.',
    );
    await expectNoTechnicalErrorDetails(banner);
  });

  test('failed household memories show an error with retry instead of an empty state', async ({
    page,
  }) => {
    await stubSession(page);
    await mockBff(page);
    let failMemories = true;
    await page.route('**/api/memories**', (route) => {
      if (route.request().method() === 'GET' && failMemories) {
        failMemories = false;
        return route.fulfill({ status: 503, json: { error: 'Simulated failure' } });
      }
      return route.fallback();
    });
    await openAppFromShell(page, 'Dashboard');

    const activity = page.locator('mw-recent-activity-feed');
    const errorState = activity.locator('.mw-error-state');
    await expect(errorState).toContainText('Recent activity unavailable');
    await expect(errorState).toHaveAttribute('role', 'alert');
    await expect(activity.locator('.mw-empty-state')).toHaveCount(0);
    await expect(activity.getByText('No memories yet')).toHaveCount(0);
    await expectNoTechnicalErrorDetails(errorState);

    await activity.getByRole('button', { name: 'Try again' }).click();

    await expect(page.getByText('First day at the lake')).toBeVisible();
    await expect(activity.locator('.mw-error-state')).toHaveCount(0);
  });

  test('observer sees read-only dashboard actions without capture or admin creation', async ({
    page,
  }) => {
    await stubSession(page, OBSERVER_PRINCIPAL);
    await mockBff(page);
    await openAppFromShell(page, 'Dashboard');

    await expect(page.getByRole('heading', { name: 'Your Family' })).toBeVisible();
    await expect(page.getByRole('link', { name: 'Capture Memory' })).toHaveCount(0);
    await expect(page.getByRole('button', { name: 'New household' })).toHaveCount(0);
    await expect(page.getByRole('button', { name: 'New chronicle' })).toHaveCount(0);
    await expect(page.getByRole('link', { name: 'Ask Prompter' })).toHaveCount(0);
    await expect(page.getByRole('link', { name: 'View Timeline' })).toBeVisible();
    await expect(page.getByRole('button', { name: /Memory actions/ })).toHaveCount(0);
  });

  test('full contributor can capture and prompt but cannot manage the household', async ({
    page,
  }) => {
    await stubSession(page, FULL_CONTRIBUTOR_PRINCIPAL);
    await mockBff(page);
    await openAppFromShell(page, 'Dashboard');

    await expect(page.getByRole('link', { name: 'Capture Memory' })).toBeVisible();
    await expect(page.getByRole('link', { name: 'Ask Prompter' }).first()).toBeVisible();
    await expect(
      page.locator('mw-recent-activity-feed').getByRole('link', { name: 'Ask Prompter' }),
    ).toBeVisible();
    await expect(page.getByRole('button', { name: 'New household' })).toHaveCount(0);
    await expect(page.getByRole('button', { name: 'New chronicle' })).toHaveCount(0);
    await expect(page.getByRole('link', { name: /Pending reviews/ })).toHaveCount(0);
  });

  test('empty recent moments offers a permitted capture action', async ({ page }) => {
    await stubSession(page);
    await mockBff(page, { memories: [] });
    await openAppFromShell(page, 'Dashboard');

    const activity = page.locator('mw-recent-activity-feed');
    await expect(activity.getByText('No memories yet')).toBeVisible();
    await expect(activity.locator('.mw-error-state')).toHaveCount(0);
    await expect(activity.getByRole('link', { name: 'Capture a memory' })).toBeVisible();
  });

  test('dashboard layout does not overflow at 320px', async ({ page }) => {
    await page.setViewportSize({ width: 320, height: 800 });
    await stubSession(page);
    await mockBff(page);
    await openAppFromShell(page, 'Dashboard');
    await expect(page.getByRole('heading', { name: 'Your Family' })).toBeVisible();
    await expectNoHorizontalPageOverflow(page);
  });

  test('network failure shows a friendly connection error', async ({ page }) => {
    await stubSession(page);
    await page.route('**/api/households**', (route) => route.abort());
    await openAppFromShell(page, 'Dashboard');

    const banner = page.locator('.mw-error-state');
    await expect(banner).toContainText(
      'We could not reach the service. Please check your connection and try again.',
    );
    await expectNoTechnicalErrorDetails(banner);
  });
});
