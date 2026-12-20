import type { Locator, Page } from '@playwright/test';
import { expect } from '@playwright/test';

export interface MockBffFailureOptions {
  method?: string;
  status?: number;
}

/** Fails matching BFF requests while leaving other handlers in place. */
export async function mockBffFailure(
  page: Page,
  path: string,
  options: MockBffFailureOptions = {},
): Promise<void> {
  const status = options.status ?? 503;
  await page.route(`**${path}**`, (route) => {
    if (options.method && route.request().method() !== options.method) {
      return route.fallback();
    }
    return route.fulfill({ status, json: { error: 'Simulated BFF failure' } });
  });
}

/** Asserts the UI never leaks technical API details. */
export async function expectNoTechnicalErrorDetails(locator: Locator): Promise<void> {
  const text = (await locator.textContent()) ?? '';
  expect(text).not.toMatch(/BFF request failed|\/api\/|\b(?:4\d\d|5\d\d)\b/);
}
