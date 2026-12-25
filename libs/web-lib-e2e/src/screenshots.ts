import { expect, test, type Page, type TestInfo } from '@playwright/test';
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
    window.scrollTo(0, 0);
    await document.fonts.ready;
  });
  await expectScreenshotLayout(page);
  const path = screenshotPath(app, testInfo.project.name, state);
  mkdirSync(dirname(path), { recursive: true });
  await page.screenshot({ path, fullPage: true, animations: 'disabled', caret: 'hide' });
  await testInfo.attach(`${deviceSlug(testInfo.project.name)}/${state}.png`, {
    path,
    contentType: 'image/png',
  });
  return path;
}

/** Asserts deterministic responsive invariants before capturing a screenshot. */
async function expectScreenshotLayout(page: Page): Promise<void> {
  const metrics = await page.evaluate(() => {
    const header = document.querySelector<HTMLElement>('.shell-header');
    const main = document.querySelector<HTMLElement>('.shell-main');
    const headerBox = header?.getBoundingClientRect();
    const mainBox = main?.getBoundingClientRect();
    const criticalControls = Array.from(
      document.querySelectorAll<HTMLElement>(
        '.shell-header a, .shell-header button, .shell-main h1, .shell-main button, .shell-main a[href]',
      ),
    )
      .filter((element) => {
        const style = getComputedStyle(element);
        const rect = element.getBoundingClientRect();
        return style.display !== 'none' && style.visibility !== 'hidden' && rect.width > 0;
      })
      .filter((element) => {
        const rect = element.getBoundingClientRect();
        return rect.right > window.innerWidth + 1 || rect.left < -1;
      })
      .map(
        (element) =>
          `${element.tagName.toLowerCase()}${element.className ? '.' + element.className : ''}`,
      );
    const sidebar = document.querySelector<HTMLElement>('.shell-sidebar');
    const sidebarBox = sidebar?.getBoundingClientRect();
    const sidebarVisible = Boolean(
      sidebar &&
      sidebarBox &&
      getComputedStyle(sidebar).display !== 'none' &&
      getComputedStyle(sidebar).visibility !== 'hidden' &&
      sidebarBox.width > 0,
    );
    const sidebarTargets = sidebarVisible
      ? Array.from(sidebar.querySelectorAll<HTMLElement>('.nav-link, .nav-more-toggle'))
          .filter((element) => {
            const style = getComputedStyle(element);
            const rect = element.getBoundingClientRect();
            return (
              style.display !== 'none' &&
              style.visibility !== 'hidden' &&
              rect.width > 0 &&
              rect.height > 0
            );
          })
          .filter((element) => {
            const rect = element.getBoundingClientRect();
            return (
              rect.width < 43.5 ||
              rect.height < 43.5 ||
              rect.right > window.innerWidth + 1 ||
              rect.left < -1 ||
              rect.bottom > window.innerHeight + 1 ||
              rect.top < -1
            );
          })
          .map(
            (element) => `${element.className}:${JSON.stringify(element.getBoundingClientRect())}`,
          )
      : [];
    const mobileFixedNavOffViewport = Boolean(
      sidebarVisible &&
      sidebar &&
      sidebarBox &&
      getComputedStyle(sidebar).position === 'fixed' &&
      sidebarBox.bottom > window.innerHeight + 1,
    );
    return {
      scrollWidth: document.documentElement.scrollWidth,
      viewportWidth: window.innerWidth,
      headerBottom: headerBox?.bottom ?? null,
      mainTop: mainBox?.top ?? null,
      criticalControls,
      sidebarTargets,
      mobileFixedNavOffViewport,
    };
  });
  expect(metrics.scrollWidth, 'document must not overflow horizontally').toBeLessThanOrEqual(
    metrics.viewportWidth + 1,
  );
  if (metrics.headerBottom !== null && metrics.mainTop !== null) {
    expect(metrics.mainTop, 'header must not overlap main content').toBeGreaterThanOrEqual(
      metrics.headerBottom - 1,
    );
  }
  expect(metrics.criticalControls, 'critical controls must remain in viewport').toEqual([]);
  expect(
    metrics.sidebarTargets,
    'navigation targets must remain reachable and touch-sized',
  ).toEqual([]);
  expect(metrics.mobileFixedNavOffViewport, 'fixed mobile navigation must stay on screen').toBe(
    false,
  );
}
