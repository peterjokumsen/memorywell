import type { Role } from '@memorywell/ts-lib-domain';
import type { Page } from '@playwright/test';
import { SCREENSHOTS_ENV } from './playwright.ts';

const SCREENSHOT_FIXED_TIME = new Date('2026-12-15T12:00:00.000Z');

export interface StubPrincipal {
  userId: string;
  userDetails: string;
  role?: Role | null;
  status?: 'ready' | 'unassigned' | 'setup_required';
  householdId?: string;
  contributorId?: string;
}

export const OWNER_PRINCIPAL: StubPrincipal = {
  userId: 'e2e-owner-1',
  userDetails: 'E2E Parent',
  role: 'Owner',
};

export const FULL_CONTRIBUTOR_PRINCIPAL: StubPrincipal = {
  userId: 'e2e-contributor-1',
  userDetails: 'E2E Contributor',
  role: 'Full Contributor',
};

export const OBSERVER_PRINCIPAL: StubPrincipal = {
  userId: 'e2e-observer-1',
  userDetails: 'E2E Observer',
  role: 'Observer',
};

export const RECIPIENT_PRINCIPAL: StubPrincipal = {
  userId: 'e2e-recipient-1',
  userDetails: 'E2E Recipient',
  role: 'Recipient',
};

export const UNASSIGNED_PRINCIPAL: StubPrincipal = {
  userId: 'e2e-unassigned-1',
  userDetails: 'E2E Invitee',
  status: 'unassigned',
};

export function sessionBody(principal: StubPrincipal = OWNER_PRINCIPAL) {
  const status = principal.status ?? (principal.role ? 'ready' : 'unassigned');
  const householdId = principal.householdId ?? 'household-1';
  const contributorId = principal.contributorId ?? 'contributor-1';
  const memberships =
    status === 'ready' && principal.role
      ? [{ householdId, contributorId, role: principal.role }]
      : [];
  return {
    status,
    user: {
      userId: principal.userId,
      displayName: principal.userDetails,
      identityProvider: 'aad',
    },
    memberships,
    canInitializeHousehold: status === 'setup_required',
  };
}

async function freezeScreenshotClock(page: Page): Promise<void> {
  if (process.env[SCREENSHOTS_ENV] === '1') {
    await page.clock.setFixedTime(SCREENSHOT_FIXED_TIME);
  }
}

export async function stubSession(page: Page, principal: StubPrincipal = OWNER_PRINCIPAL) {
  await freezeScreenshotClock(page);
  await page.route('**/api/session', (route) =>
    route.fulfill({ status: 200, json: sessionBody(principal) }),
  );
}

export async function stubSessionError(page: Page, status = 503) {
  await freezeScreenshotClock(page);
  await page.route('**/api/session', (route) =>
    route.fulfill({ status, json: { detail: 'Session unavailable' } }),
  );
}

export async function stubGuest(page: Page) {
  await freezeScreenshotClock(page);
  await page.route('**/api/session', (route) =>
    route.fulfill({ status: 401, json: { detail: 'Unauthorized' } }),
  );
}

async function clickNavLink(page: Page, navLabel: string) {
  const nav = page.getByRole('navigation', { name: 'Main navigation' });
  const direct = nav.getByRole('link', { name: navLabel });
  if (await direct.isVisible()) {
    await direct.evaluate((element: HTMLElement) => element.click());
    return;
  }
  const more = page.getByRole('button', { name: 'More navigation' });
  if (await more.isVisible()) {
    await more.click();
    await page
      .getByRole('region', { name: 'More navigation' })
      .getByRole('link', { name: navLabel })
      .evaluate((element: HTMLElement) => element.click());
    return;
  }
  await direct.evaluate((element: HTMLElement) => element.click());
}

export async function openAppFromShell(
  page: Page,
  navLabel: string,
  options: { viaDashboard?: boolean } = {},
) {
  await page.goto('/');
  await page.locator('.user-badge').waitFor({ state: 'visible' });
  if (options.viaDashboard && navLabel !== 'Dashboard') {
    await clickNavLink(page, 'Dashboard');
    await page.locator('mw-chronicle-card').first().waitFor({ state: 'visible' });
  }
  await clickNavLink(page, navLabel);
}
