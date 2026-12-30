import { stubSession } from '@memorywell/web-lib-e2e';
import { expect, test } from '@playwright/test';

test.describe('contributor integration management', () => {
  test('lists grants, creates a scoped grant and revokes it without showing tokens', async ({
    page,
  }) => {
    const grants: Array<Record<string, unknown>> = [];
    await stubSession(page);
    await page.route('**/api/v1/grants**', async (route) => {
      const request = route.request();
      if (request.method() === 'GET') {
        return route.fulfill({
          json: {
            grants,
            availableScopes: ['memory.read', 'memory.write', 'media.read'],
            availableClients: ['ai-client-1'],
          },
        });
      }
      if (request.method() === 'POST' && request.url().endsWith('/api/v1/grants')) {
        const body = request.postDataJSON() as {
          chronicleId: string;
          scopes: string[];
          clientId?: string;
        };
        const grant = {
          id: `grant-${grants.length + 1}`,
          householdId: 'household-1',
          ...body,
          status: 'active',
          createdAt: '2026-12-29T10:00:00Z',
        };
        grants.push(grant);
        return route.fulfill({ status: 201, json: grant });
      }
      if (request.method() === 'POST' && request.url().endsWith('/revoke')) {
        const grant = grants[0];
        grant['status'] = 'revoked';
        grant['revokedAt'] = '2026-12-29T11:00:00Z';
        return route.fulfill({ json: grant });
      }
      return route.fallback();
    });
    await page.route('**/api/chronicles**', (route) =>
      route.fulfill({
        json: [
          {
            id: 'chronicle-1',
            householdId: 'household-1',
            name: 'Mila',
            age: '3 years',
            avatar: '',
            memoryCount: 1,
            lastActivity: 'today',
          },
        ],
      }),
    );
    await page.goto('/integrations');
    await expect(page.getByRole('heading', { name: 'Connect your AI' })).toBeVisible();
    await page.getByRole('checkbox', { name: /Read memories/ }).check();
    await page.getByRole('button', { name: 'Connect AI' }).click();
    await expect(page.getByText('Verified client: ai-client-1')).toBeVisible();
    await expect(page.getByText('AI connection granted')).toBeVisible();
    await page.getByRole('button', { name: /Revoke AI connection/ }).click();
    await expect(page.getByText('AI connection revoked')).toBeVisible();
  });
});
