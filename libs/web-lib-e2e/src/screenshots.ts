import { test, type Page, type TestInfo } from '@playwright/test';
import { mkdirSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { SCREENSHOTS_ENV, type WebAppName } from './playwright.ts';

const workspaceRoot = resolve(import.meta.dirname, '../../..');

export const SCREENSHOT_ROOT = join(workspaceRoot, 'dist/.playwright/screenshots');

const DEVICE_SLUGS: Record<string, string> = {
  'Desktop Chrome': 'desktop-chrome',
  'iPad (gen 7)': 'ipad-gen-7',
  'Pixel 7': 'pixel-7',
};

export function deviceSlug(projectName: string): string {
  return (
    DEVICE_SLUGS[projectName] ??
    projectName
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, '-')
      .replace(/^-|-$/g, '')
  );
}

export function screenshotPath(app: WebAppName, projectName: string, state: string): string {
  return join(SCREENSHOT_ROOT, app, deviceSlug(projectName), `${state}.png`);
}

export function skipScreenshotsUnlessEnabled(): void {
  test.skip(
    process.env[SCREENSHOTS_ENV] !== '1',
    `Set ${SCREENSHOTS_ENV}=1 to capture deterministic screenshots.`,
  );
}

export async function captureScreenshot(
  page: Page,
  testInfo: TestInfo,
  app: WebAppName,
  state: string,
): Promise<string> {
  await page.waitForLoadState('networkidle');
  await page.evaluate(async () => {
    await document.fonts.ready;
  });
  const path = screenshotPath(app, testInfo.project.name, state);
  mkdirSync(dirname(path), { recursive: true });
  await page.screenshot({ path, fullPage: true, animations: 'disabled', caret: 'hide' });
  await testInfo.attach(`${deviceSlug(testInfo.project.name)}/${state}.png`, {
    path,
    contentType: 'image/png',
  });
  return path;
}
