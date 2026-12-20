import type { Page } from '@playwright/test';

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

export async function stubSession(page: Page, principal: StubPrincipal = OWNER_PRINCIPAL) {
  await page.route('**/.auth/me', (route) =>
    route.fulfill({ json: { clientPrincipal: principal } }),
  );
}
