import {
  FULL_CONTRIBUTOR_PRINCIPAL,
  OBSERVER_PRINCIPAL,
  RECIPIENT_PRINCIPAL,
  UNASSIGNED_PRINCIPAL,
  mockBff,
  openAppFromShell,
  sessionBody,
  stubGuest,
  stubSession,
  stubSessionError,
} from '@memorywell/web-lib-e2e';
import { expect, test } from '@playwright/test';

test.describe('shell', () => {
  test('guest sees the landing page with sign-in options', async ({ page }) => {
    await stubGuest(page);
    await page.goto('/');

    await expect(page.getByRole('heading', { name: 'MemoryWell' })).toBeVisible();
    await expect(page.getByRole('link', { name: 'Sign in with Microsoft' })).toBeVisible();
    await expect(page.getByRole('button', { name: 'Continue as Dev Owner' })).toHaveCount(0);
    await expect(page.getByRole('navigation', { name: 'Main navigation' })).toHaveCount(0);
  });

  test('protected deep link waits for one shared session load without exposing landing or protected content', async ({
    page,
  }) => {
    let sessionRequests = 0;
    let releaseSession: () => void = () => undefined;
    const sessionGate = new Promise<void>((resolve) => {
      releaseSession = resolve;
    });
    await page.route('**/api/session', async (route) => {
      sessionRequests += 1;
      await sessionGate;
      return route.fulfill({ status: 200, json: sessionBody() });
    });
    await mockBff(page);

    await page.goto('/dashboard', { waitUntil: 'domcontentloaded' });

    await expect(page.getByText('Checking your session')).toBeVisible();
    expect(sessionRequests).toBe(1);
    await expect(page.getByText('How it works')).toHaveCount(0);
    await expect(page.locator('mw-dashboard')).toHaveCount(0);

    releaseSession();

    await expect(page.getByRole('heading', { name: 'Your Family' })).toBeVisible();
    expect(sessionRequests).toBe(1);
    await expect(page.getByText('How it works')).toHaveCount(0);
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
    const signIn = page.getByRole('link', { name: 'Sign in with Microsoft' });
    await expect(signIn).toHaveAttribute('href', '/');
    await expect(signIn).not.toHaveAttribute('href', /.*\.auth\/.*/);
  });

  test('owner sees the full navigation including review and admin', async ({ page }) => {
    await stubSession(page);
    await page.goto('/');

    const nav = page.getByRole('navigation', { name: 'Main navigation' });
    for (const label of ['Dashboard', 'Timeline', 'Capture', 'Connect AI', 'Review', 'Admin']) {
      await expect(nav.getByRole('link', { name: label })).toBeVisible();
    }
    await expect(page.locator('.user-badge')).toContainText('E2E Parent');
    const controls = page.getByRole('group', { name: 'Account and appearance' });
    await expect(controls.getByRole('button', { name: 'Switch to dark theme' })).toBeVisible();
    await expect(controls.locator('.user-badge')).toContainText('Owner');
  });

  test('full contributor navigation excludes owner routes and direct routes are blocked', async ({
    page,
  }) => {
    await stubSession(page, FULL_CONTRIBUTOR_PRINCIPAL);
    await page.goto('/');

    const nav = page.getByRole('navigation', { name: 'Main navigation' });
    for (const label of ['Dashboard', 'Timeline', 'Capture', 'Connect AI']) {
      await expect(nav.getByRole('link', { name: label })).toBeVisible();
    }
    await expect(nav.getByRole('link', { name: 'Review' })).toHaveCount(0);
    await expect(nav.getByRole('link', { name: 'Admin' })).toHaveCount(0);

    await page.goto('/review');
    await expect(page).toHaveURL('/dashboard');
    await page.goto('/admin');
    await expect(page).toHaveURL('/dashboard');
  });

  test('observer navigation is read-only and contribution routes are blocked', async ({ page }) => {
    await stubSession(page, OBSERVER_PRINCIPAL);
    await page.goto('/');

    const nav = page.getByRole('navigation', { name: 'Main navigation' });
    for (const label of ['Dashboard', 'Timeline']) {
      await expect(nav.getByRole('link', { name: label })).toBeVisible();
    }
    for (const label of ['Capture', 'Connect AI', 'Review', 'Admin']) {
      await expect(nav.getByRole('link', { name: label })).toHaveCount(0);
    }

    await page.goto('/capture');
    await expect(page).toHaveURL('/dashboard');
    await page.goto('/integrations');
    await expect(page).toHaveURL('/dashboard');
  });

  test('locked recipient sees the locked view and cannot reach member routes', async ({ page }) => {
    await stubSession(page, RECIPIENT_PRINCIPAL);
    await page.goto('/dashboard');

    await expect(page).toHaveURL('/locked');
    await expect(page.getByRole('heading', { name: 'Your chronicle is locked' })).toBeVisible();
    await expect(page.getByText('A keepsake in waiting')).toBeVisible();
    await expect(page.getByRole('navigation', { name: 'Main navigation' })).toHaveCount(0);

    await page.goto('/capture');
    await expect(page).toHaveURL('/locked');
    await page.goto('/admin');
    await expect(page).toHaveURL('/locked');
  });

  test('authenticated navigation without loaded chronicles shows a meaningful no-selection state', async ({
    page,
  }) => {
    await stubSession(page);
    await page.goto('/');
    await expect(page.locator('.chronicle-context')).toContainText('No chronicle selected');
    await expect(
      page.locator('.chronicle-context').getByRole('link', { name: 'Choose' }),
    ).toBeVisible();
  });

  test('active route and current chronicle are clear after opening the dashboard', async ({
    page,
  }) => {
    await stubSession(page);
    await mockBff(page);
    await openAppFromShell(page, 'Dashboard');
    await expect(page.getByRole('heading', { name: 'Your Family' })).toBeVisible();

    const dashboardLink = page
      .getByRole('navigation', { name: 'Main navigation' })
      .getByRole('link', { name: 'Dashboard' });
    await expect(dashboardLink).toHaveAttribute('aria-current', 'page');
    await expect(dashboardLink).toHaveClass(/is-active/);
    await expect(page.locator('.chronicle-context')).toContainText('Mila');
  });

  test('theme control toggles the active theme', async ({ page }) => {
    await stubSession(page);
    await page.goto('/');

    const toggle = page.getByRole('button', { name: 'Switch to dark theme' });
    await expect(page.locator('html')).toHaveAttribute('data-theme', 'light');
    await toggle.click();
    await expect(page.getByRole('button', { name: 'Switch to light theme' })).toBeVisible();
    await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark');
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

    await expect(page.getByText('This page could not load')).toBeVisible();
  });

  test('unassigned signed-in member sees awaiting invitation without navigation', async ({
    page,
  }) => {
    await stubSession(page, UNASSIGNED_PRINCIPAL);
    await page.goto('/');

    await expect(
      page.getByRole('heading', { name: 'Awaiting a household invitation' }),
    ).toBeVisible();
    await expect(page.getByRole('navigation', { name: 'Main navigation' })).toHaveCount(0);
    await expect(page.locator('.user-role')).toContainText('Awaiting invite');
    await expect(page.getByRole('banner').getByRole('link', { name: 'Sign out' })).toBeVisible();
  });

  test('session lookup failure shows a distinguishable retryable state', async ({ page }) => {
    await stubSessionError(page);
    await page.goto('/');

    await expect(page.getByRole('heading', { name: 'Session unavailable' })).toBeVisible();
    await expect(page.getByRole('button', { name: 'Retry session' })).toBeVisible();
    await expect(page.getByRole('navigation', { name: 'Main navigation' })).toHaveCount(0);
    await expect(page.getByText('Guest')).toHaveCount(0);
  });

  test('designated initial owner creates the first household and enters the dashboard', async ({
    page,
  }) => {
    let created = false;
    await mockBff(page, {
      households: [],
      chronicles: [],
      contributors: [],
      invites: [],
      memories: [],
      flags: [],
    });
    await page.route('**/api/households', async (route) => {
      if (route.request().method() === 'POST') created = true;
      await route.fallback();
    });
    await page.route('**/api/session', (route) =>
      route.fulfill({
        status: 200,
        json: sessionBody(
          created
            ? {
                userId: 'e2e-setup-1',
                userDetails: 'E2E Setup Owner',
                role: 'Owner',
                status: 'ready',
                householdId: 'household-created',
                contributorId: 'contributor-1',
              }
            : {
                userId: 'e2e-setup-1',
                userDetails: 'E2E Setup Owner',
                status: 'setup_required',
              },
        ),
      }),
    );
    await page.goto('/');

    await expect(page.getByRole('heading', { name: 'Set up your household' })).toBeVisible();
    await expect(page.getByRole('navigation', { name: 'Main navigation' })).toHaveCount(0);
    await expect(page.locator('.user-role')).toContainText('Initial setup');
    await page.locator('input[name="householdName"]').fill('The New Family');
    await page.getByRole('button', { name: 'Create household' }).click();

    await expect(page).toHaveURL(/\/dashboard$/);
    await expect(page.getByRole('heading', { name: 'Your Family' })).toBeVisible();
    await expect(page.locator('.mw-page-subtitle')).toHaveText('The New Family');
    await expect(page.locator('.user-role')).toContainText('Owner');
    await expect(page.getByRole('navigation', { name: 'Main navigation' })).toBeVisible();
  });
});
