import type { Page } from '@playwright/test';
import { SCREENSHOTS_ENV } from './playwright.ts';

const SCREENSHOT_FIXED_TIME = new Date('2026-12-15T12:00:00.000Z');

export interface StubPrincipal {
  userId: string;
  userDetails: string;
  userRoles?: string[];
}

export const OWNER_PRINCIPAL: StubPrincipal = {
  userId: 'e2e-owner-1',
  userDetails: 'E2E Parent',
  userRoles: ['authenticated', 'Owner'],
};

async function freezeScreenshotClock(page: Page): Promise<void> {
  if (process.env[SCREENSHOTS_ENV] === '1') {
    await page.clock.setFixedTime(SCREENSHOT_FIXED_TIME);
  }
}

export async function stubSession(page: Page, principal: StubPrincipal = OWNER_PRINCIPAL) {
  await freezeScreenshotClock(page);
  await page.route('**/.auth/me', (route) =>
    route.fulfill({ json: { clientPrincipal: principal } }),
  );
}

export async function stubGuest(page: Page) {
  await freezeScreenshotClock(page);
  await page.route('**/.auth/me', (route) => route.fulfill({ json: { clientPrincipal: null } }));
}

async function clickNavLink(page: Page, navLabel: string) {
  await page
    .getByRole('navigation', { name: 'Main navigation' })
    .getByRole('link', { name: navLabel })
    .evaluate((element: HTMLElement) => element.click());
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
