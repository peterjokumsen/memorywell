import {
  OWNER_PRINCIPAL,
  SAMPLE_CHRONICLE,
  mockBff,
  openAppFromShell,
  stubSession,
} from '@memorywell/web-lib-e2e';
import { expect, test, type Page } from '@playwright/test';

async function expectNoHorizontalOverflow(page: Page) {
  const overflow = await page.evaluate(() => ({
    documentWidth: document.documentElement.scrollWidth,
    bodyWidth: document.body.scrollWidth,
    viewportWidth: window.innerWidth,
  }));
  expect(overflow.documentWidth).toBeLessThanOrEqual(overflow.viewportWidth + 1);
  expect(overflow.bodyWidth).toBeLessThanOrEqual(overflow.viewportWidth + 1);
}

async function expectNoShellOverlap(page: Page) {
  const problems = await page.evaluate(() => {
    const rectFor = (selector: string) => {
      const element = document.querySelector(selector);
      if (!element) return null;
      const rect = element.getBoundingClientRect();
      return { selector, left: rect.left, right: rect.right, top: rect.top, bottom: rect.bottom };
    };
    const pairs: Array<[string, string]> = [
      ['.brand', '.shell-controls'],
      ['.brand', '.chronicle-context'],
      ['.chronicle-context', '.shell-controls'],
      ['.shell-header', '.shell-nav'],
      ['.shell-header', '.mw-page-header'],
      ['.shell-nav', '.mw-page-header'],
      ['.mw-page-heading', '.mw-page-actions'],
    ];
    const overlaps: string[] = [];
    for (const [leftSelector, rightSelector] of pairs) {
      const left = rectFor(leftSelector);
      const right = rectFor(rightSelector);
      if (!left || !right) continue;
      const overlapX = Math.min(left.right, right.right) - Math.max(left.left, right.left);
      const overlapY = Math.min(left.bottom, right.bottom) - Math.max(left.top, right.top);
      if (overlapX > 1 && overlapY > 1) {
        overlaps.push(`${leftSelector} overlaps ${rightSelector}`);
      }
    }
    const viewportWidth = window.innerWidth;
    const clipped = Array.from(
      document.querySelectorAll('.mw-page-actions > *, .shell-controls, .shell-controls > *'),
    )
      .filter((element) => {
        const rect = element.getBoundingClientRect();
        return rect.width > 0 && (rect.left < -1 || rect.right > viewportWidth + 1);
      })
      .map((element) => element.className || element.tagName);
    return [...overlaps, ...clipped.map((name) => `clipped: ${name}`)];
  });
  expect(problems).toEqual([]);
}

const responsiveViewports = [
  { name: '320px', width: 320, height: 700 },
  { name: 'Pixel 7', width: 412, height: 915 },
  { name: 'iPad', width: 810, height: 1080 },
  { name: 'desktop', width: 1280, height: 900 },
];

test.describe('responsive shell and dashboard', () => {
  for (const viewport of responsiveViewports) {
    test(`dashboard avoids overlap and horizontal overflow at ${viewport.name}`, async ({
      page,
    }) => {
      await page.setViewportSize({ width: viewport.width, height: viewport.height });
      await stubSession(page, OWNER_PRINCIPAL);
      await mockBff(page);
      await openAppFromShell(page, 'Dashboard');

      await expect(page.getByRole('heading', { name: 'Household & Chronicles' })).toBeVisible();
      await expect(page.locator('.chronicle-context__name')).toHaveText('Mila');
      await expectNoHorizontalOverflow(page);
      await expectNoShellOverlap(page);

      const navBox = await page.locator('.shell-nav').boundingBox();
      const mainBox = await page.locator('.shell-main').boundingBox();
      expect(navBox).not.toBeNull();
      expect(mainBox).not.toBeNull();
      if (!navBox || !mainBox) return;

      if (viewport.width >= 1024) {
        expect(navBox.width).toBeGreaterThanOrEqual(200);
        expect(navBox.x + navBox.width).toBeLessThanOrEqual(mainBox.x + 1);
        const position = await page
          .locator('.shell-nav')
          .evaluate((element) => getComputedStyle(element).position);
        expect(position).toBe('sticky');
      } else if (viewport.width >= 768) {
        expect(navBox.width).toBeGreaterThanOrEqual(72);
        expect(navBox.width).toBeLessThanOrEqual(104);
        expect(navBox.x + navBox.width).toBeLessThanOrEqual(mainBox.x + 1);
      } else {
        const navRect = await page.locator('.shell-nav').evaluate((element) => {
          const rect = element.getBoundingClientRect();
          return { bottom: rect.bottom, width: rect.width };
        });
        expect(Math.abs(navRect.bottom - viewport.height)).toBeLessThanOrEqual(1);
        expect(Math.abs(navRect.width - viewport.width)).toBeLessThanOrEqual(1);
      }
    });
  }

  test('long chronicle, account and page titles wrap without overflow at 320px', async ({
    page,
  }) => {
    await page.setViewportSize({ width: 320, height: 700 });
    await stubSession(page, {
      userId: 'e2e-long-title',
      userDetails: 'A Very Long Synthetic Parent Name That Must Truncate Gracefully',
      userRoles: ['authenticated', 'Owner'],
    });
    await mockBff(page, {
      households: [
        { id: 'household-1', name: 'The Extremely Long Synthetic Multi-Generational Household' },
      ],
      chronicles: [
        {
          ...SAMPLE_CHRONICLE,
          name: 'Alexandria-Cassandra Theodora The Long Named Chronicle',
        },
      ],
    });
    await openAppFromShell(page, 'Dashboard');
    await expect(page.locator('.chronicle-context__name')).toHaveText(
      'Alexandria-Cassandra Theodora The Long Named Chronicle',
    );

    await page.locator('.mw-page-title').evaluate((element) => {
      element.textContent =
        'Household & Chronicles With An Exceptionally Long Descriptive Page Title That Must Wrap';
    });

    await expectNoHorizontalOverflow(page);
    await expectNoShellOverlap(page);
  });
});
