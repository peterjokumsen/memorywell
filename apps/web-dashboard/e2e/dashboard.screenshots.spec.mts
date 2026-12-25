import {
  SAMPLE_CHRONICLE,
  SAMPLE_HOUSEHOLD,
  SAMPLE_MEMORIES,
  captureScreenshot,
  mockBff,
  mockBffFailure,
  openAppFromShell,
  skipScreenshotsUnlessEnabled,
  stubSession,
} from '@memorywell/web-lib-e2e';
import { expect, test } from '@playwright/test';

const MULTI_CHRONICLE_FIXTURE = {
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
    ...SAMPLE_MEMORIES,
    {
      ...SAMPLE_MEMORIES[0],
      id: 'theo-memory-1',
      chronicleId: 'chronicle-2',
      text: 'First smile for Theo',
      date: '2026-12-02',
    },
  ],
};

test.describe('dashboard screenshots', () => {
  skipScreenshotsUnlessEnabled();

  test('populated', async ({ page }, testInfo) => {
    await stubSession(page);
    await mockBff(page);
    await openAppFromShell(page, 'Dashboard');
    await expect(page.getByRole('heading', { name: 'Your Family' })).toBeVisible();
    await expect(page.getByText('First day at the lake')).toBeVisible();
    await captureScreenshot(page, testInfo, 'web-dashboard', 'populated');
  });

  test('populated dark mode', async ({ page }, testInfo) => {
    await page.emulateMedia({ colorScheme: 'dark' });
    await stubSession(page);
    await mockBff(page);
    await openAppFromShell(page, 'Dashboard');
    await expect(page.getByRole('heading', { name: 'Your Family' })).toBeVisible();
    await expect(page.getByText('First day at the lake')).toBeVisible();
    await captureScreenshot(page, testInfo, 'web-dashboard', 'populated-dark');
  });

  test('onboarding', async ({ page }, testInfo) => {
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
    await captureScreenshot(page, testInfo, 'web-dashboard', 'onboarding');
  });

  test('empty memories dark mode', async ({ page }, testInfo) => {
    await page.emulateMedia({ colorScheme: 'dark' });
    await stubSession(page);
    await mockBff(page, { memories: [] });
    await openAppFromShell(page, 'Dashboard');
    await expect(page.getByText('No memories yet')).toBeVisible();
    await captureScreenshot(page, testInfo, 'web-dashboard', 'empty-memories-dark');
  });

  test('privacy menu open', async ({ page }, testInfo) => {
    await stubSession(page);
    await mockBff(page);
    await openAppFromShell(page, 'Dashboard');
    await page
      .locator('mw-recent-activity-feed')
      .getByRole('button', { name: 'Memory actions for Grandma June' })
      .first()
      .click();
    await expect(page.getByRole('menu')).toContainText('Visibility: Shared with family');
    await captureScreenshot(page, testInfo, 'web-dashboard', 'privacy-menu-open');
  });

  test('empty chronicles', async ({ page }, testInfo) => {
    await stubSession(page);
    await mockBff(page, { chronicles: [], memories: [] });
    await openAppFromShell(page, 'Dashboard');
    await expect(page.getByText('No chronicles yet')).toBeVisible();
    await captureScreenshot(page, testInfo, 'web-dashboard', 'empty-chronicles');
  });

  test('empty memories', async ({ page }, testInfo) => {
    await stubSession(page);
    await mockBff(page, { memories: [] });
    await openAppFromShell(page, 'Dashboard');
    await expect(page.getByText('No memories yet')).toBeVisible();
    await expect(page.locator('mw-recent-activity-feed .mw-empty-card')).toBeVisible();
    await captureScreenshot(page, testInfo, 'web-dashboard', 'empty-memories');
  });

  test('multi-chronicle', async ({ page }, testInfo) => {
    await stubSession(page);
    await mockBff(page, MULTI_CHRONICLE_FIXTURE);
    await openAppFromShell(page, 'Dashboard');
    await expect(page.locator('mw-chronicle-card').filter({ hasText: 'Mila' })).toBeVisible();
    await expect(page.locator('mw-chronicle-card').filter({ hasText: 'Theo' })).toBeVisible();
    await captureScreenshot(page, testInfo, 'web-dashboard', 'multi-chronicle');
  });

  test('multi-chronicle dark mode', async ({ page }, testInfo) => {
    await page.emulateMedia({ colorScheme: 'dark' });
    await stubSession(page);
    await mockBff(page, MULTI_CHRONICLE_FIXTURE);
    await openAppFromShell(page, 'Dashboard');
    await expect(page.locator('mw-chronicle-card').filter({ hasText: 'Mila' })).toBeVisible();
    await expect(page.locator('mw-chronicle-card').filter({ hasText: 'Theo' })).toBeVisible();
    await captureScreenshot(page, testInfo, 'web-dashboard', 'multi-chronicle-dark');
  });

  test('long content', async ({ page }, testInfo) => {
    await stubSession(page, {
      userId: 'e2e-long-owner',
      userDetails: 'Alexandria Montgomery Family Archivist',
      role: 'Owner',
    });
    await mockBff(page, {
      households: [
        {
          ...SAMPLE_HOUSEHOLD,
          name: 'The Jokumsen and Montgomery Extended Family Archive Household',
        },
      ],
      chronicles: [
        {
          ...SAMPLE_CHRONICLE,
          name: 'The very long chronicle name for Mila and the whole family keepsake',
        },
      ],
      memories: [
        {
          ...SAMPLE_MEMORIES[0],
          authorAlias: 'Grandma June with a very long family display alias',
          milestoneChapter: 'Autumn adventures and first steps',
          text: 'A deliberately long synthetic memory describing a family walk through the park, collecting leaves, watching ducks, and sharing a picnic while every detail wraps cleanly without causing page overflow.',
        },
      ],
    });
    await openAppFromShell(page, 'Dashboard');
    await expect(page.getByText(/deliberately long synthetic memory/)).toBeVisible();
    await expect(page.getByRole('link', { name: 'Capture Memory' })).toBeVisible();
    await captureScreenshot(page, testInfo, 'web-dashboard', 'long-content');
  });

  test('long content dark mode', async ({ page }, testInfo) => {
    await page.emulateMedia({ colorScheme: 'dark' });
    await stubSession(page, {
      userId: 'e2e-long-owner',
      userDetails: 'Alexandria Montgomery Family Archivist',
      role: 'Owner',
    });
    await mockBff(page, {
      households: [
        {
          ...SAMPLE_HOUSEHOLD,
          name: 'The Jokumsen and Montgomery Extended Family Archive Household',
        },
      ],
      chronicles: [
        {
          ...SAMPLE_CHRONICLE,
          name: 'The very long chronicle name for Mila and the whole family keepsake',
        },
      ],
      memories: [
        {
          ...SAMPLE_MEMORIES[0],
          authorAlias: 'Grandma June with a very long family display alias',
          milestoneChapter: 'Autumn adventures and first steps',
          text: 'A deliberately long synthetic memory describing a family walk through the park, collecting leaves, watching ducks, and sharing a picnic while every detail wraps cleanly without causing page overflow.',
        },
      ],
    });
    await openAppFromShell(page, 'Dashboard');
    await expect(page.getByText(/deliberately long synthetic memory/)).toBeVisible();
    await captureScreenshot(page, testInfo, 'web-dashboard', 'long-content-dark');
  });

  test('error', async ({ page }, testInfo) => {
    await stubSession(page);
    await mockBff(page);
    await mockBffFailure(page, '/api/households');
    await openAppFromShell(page, 'Dashboard');
    await expect(page.locator('.mw-error-state')).toBeVisible();
    await captureScreenshot(page, testInfo, 'web-dashboard', 'error');
  });

  test('activity error', async ({ page }, testInfo) => {
    await stubSession(page);
    await mockBff(page);
    await mockBffFailure(page, '/api/memories', { method: 'GET' });
    await openAppFromShell(page, 'Dashboard');
    const activity = page.locator('mw-recent-activity-feed');
    await expect(activity.locator('.mw-error-state')).toContainText('Recent activity unavailable');
    await expect(activity.locator('.mw-empty-state')).toHaveCount(0);
    await captureScreenshot(page, testInfo, 'web-dashboard', 'activity-error');
  });

  test('onboarding dark', async ({ page }, testInfo) => {
    await page.emulateMedia({ colorScheme: 'dark' });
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
    await captureScreenshot(page, testInfo, 'web-dashboard', 'onboarding-dark');
  });

  test('empty chronicles dark', async ({ page }, testInfo) => {
    await page.emulateMedia({ colorScheme: 'dark' });
    await stubSession(page);
    await mockBff(page, { chronicles: [], memories: [] });
    await openAppFromShell(page, 'Dashboard');
    await expect(page.getByText('No chronicles yet')).toBeVisible();
    await captureScreenshot(page, testInfo, 'web-dashboard', 'empty-chronicles-dark');
  });

  test('error dark', async ({ page }, testInfo) => {
    await page.emulateMedia({ colorScheme: 'dark' });
    await stubSession(page);
    await mockBff(page);
    await mockBffFailure(page, '/api/households');
    await openAppFromShell(page, 'Dashboard');
    await expect(page.locator('.mw-error-state')).toBeVisible();
    await captureScreenshot(page, testInfo, 'web-dashboard', 'error-dark');
  });

  test('activity error dark mode', async ({ page }, testInfo) => {
    await page.emulateMedia({ colorScheme: 'dark' });
    await stubSession(page);
    await mockBff(page);
    await mockBffFailure(page, '/api/memories', { method: 'GET' });
    await openAppFromShell(page, 'Dashboard');
    const activity = page.locator('mw-recent-activity-feed');
    await expect(activity.locator('.mw-error-state')).toContainText('Recent activity unavailable');
    await captureScreenshot(page, testInfo, 'web-dashboard', 'activity-error-dark');
  });
});
