import {
  FULL_CONTRIBUTOR_PRINCIPAL,
  OBSERVER_PRINCIPAL,
  SAMPLE_CHRONICLE,
  mockBff,
  openAppFromShell,
  stubSession,
} from '@memorywell/web-lib-e2e';
import { expect, test, type Page } from '@playwright/test';

interface BoxLike {
  x: number;
  y: number;
  width: number;
  height: number;
}

function expectBoxWithinViewport(value: number, viewport: number): void {
  expect(value).toBeLessThanOrEqual(viewport + 1);
  expect(value).toBeGreaterThanOrEqual(-1);
}

async function boxFor(page: Page, selector: string): Promise<BoxLike> {
  const box = await page.locator(selector).boundingBox();
  expect(box).not.toBeNull();
  return box as BoxLike;
}

async function expectNoHorizontalOverflow(page: Page): Promise<void> {
  const metrics = await page.evaluate(() => {
    const viewport = window.innerWidth;
    const scrollWidth = document.documentElement.scrollWidth;
    const offenders = Array.from(document.querySelectorAll<HTMLElement>('body *'))
      .filter((element) => {
        const style = getComputedStyle(element);
        if (style.display === 'none' || style.visibility === 'hidden' || style.opacity === '0') {
          return false;
        }
        const rect = element.getBoundingClientRect();
        return rect.width > 0 && (rect.right > viewport + 1 || rect.left < -1);
      })
      .map((element) => {
        const rect = element.getBoundingClientRect();
        return `${element.tagName.toLowerCase()}.${element.className}@${Math.round(rect.left)}-${Math.round(rect.right)}`;
      });
    return { scrollWidth, viewport, offenders };
  });
  expect(metrics.scrollWidth).toBeLessThanOrEqual(metrics.viewport + 1);
  expect(metrics.offenders).toEqual([]);
}

async function expectHeaderBeforeMain(page: Page): Promise<void> {
  const header = await boxFor(page, '.shell-header');
  const main = await boxFor(page, '.shell-main');
  expect(main.y).toBeGreaterThanOrEqual(header.y + header.height - 1);
}

test.describe('responsive shell navigation', () => {
  test('mobile shows bottom navigation with an accessible overflow disclosure', async ({
    page,
  }) => {
    await page.setViewportSize({ width: 320, height: 800 });
    await stubSession(page);
    await mockBff(page);
    await page.goto('/');

    const nav = page.getByRole('navigation', { name: 'Main navigation' });
    await expect(nav.getByRole('link', { name: 'Dashboard' })).toBeVisible();
    await expect(nav.getByRole('link', { name: 'Timeline' })).toBeVisible();
    await expect(nav.getByRole('link', { name: 'Capture' })).toBeVisible();
    await expect(nav.getByRole('link', { name: 'Prompter' })).toBeHidden();

    const more = page.getByRole('button', { name: 'More navigation' });
    await expect(more).toBeVisible();
    await expect(more).toHaveAttribute('aria-expanded', 'false');

    const navBox = await boxFor(page, '.shell-sidebar');
    expect(navBox.y + navBox.height).toBeGreaterThan(795);
    expectBoxWithinViewport(navBox.x + navBox.width, 320);

    for (const locator of [
      nav.getByRole('link', { name: 'Dashboard' }),
      nav.getByRole('link', { name: 'Timeline' }),
      nav.getByRole('link', { name: 'Capture' }),
      more,
      page.getByRole('button', { name: 'Switch to dark theme' }),
    ]) {
      const box = await locator.boundingBox();
      expect(box).not.toBeNull();
      const measured = box as BoxLike;
      expect(measured.height).toBeGreaterThanOrEqual(44);
      expect(measured.width).toBeGreaterThanOrEqual(44);
    }

    await more.focus();
    await page.keyboard.press('Enter');
    await expect(more).toHaveAttribute('aria-expanded', 'true');
    const panel = page.getByRole('region', { name: 'More navigation' });
    await expect(panel).toBeVisible();
    for (const label of ['Prompter', 'Review', 'Admin']) {
      await expect(panel.getByRole('link', { name: label })).toBeVisible();
    }
    await expectNoHorizontalOverflow(page);
    for (const label of ['Prompter', 'Review', 'Admin']) {
      const box = await panel.getByRole('link', { name: label }).boundingBox();
      expect(box).not.toBeNull();
      expect((box as BoxLike).height).toBeGreaterThanOrEqual(44);
      expect((box as BoxLike).width).toBeGreaterThanOrEqual(44);
    }

    await page.keyboard.press('Tab');
    await expect(panel.getByRole('link', { name: 'Prompter' })).toBeFocused();
    await page.keyboard.press('Tab');
    await expect(panel.getByRole('link', { name: 'Review' })).toBeFocused();
    await page.keyboard.press('Tab');
    await expect(panel.getByRole('link', { name: 'Admin' })).toBeFocused();
    await page.locator('main').focus();
    await expect(panel).toHaveCount(0);
    await expect(more).toHaveAttribute('aria-expanded', 'false');

    await more.focus();
    await page.keyboard.press('Enter');
    await expect(panel).toBeVisible();
    await page.keyboard.press('Escape');
    await expect(more).toHaveAttribute('aria-expanded', 'false');
    await expect(panel).toHaveCount(0);
    await expect(more).toBeFocused();

    await more.click();
    await expect(panel).toBeVisible();
    await page.locator('main').click({ position: { x: 8, y: 8 } });
    await expect(panel).toHaveCount(0);
  });

  test('observer mobile navigation shows only read-only destinations', async ({ page }) => {
    await page.setViewportSize({ width: 320, height: 800 });
    await stubSession(page, OBSERVER_PRINCIPAL);
    await mockBff(page);
    await page.goto('/');

    const nav = page.getByRole('navigation', { name: 'Main navigation' });
    await expect(nav.getByRole('link', { name: 'Dashboard' })).toBeVisible();
    await expect(nav.getByRole('link', { name: 'Timeline' })).toBeVisible();
    await expect(nav.getByRole('link', { name: 'Capture' })).toHaveCount(0);
    await expect(page.getByRole('button', { name: 'More navigation' })).toHaveCount(0);
    await expect(page.getByRole('link', { name: 'Capture a Memory' })).toHaveCount(0);
    await expectNoHorizontalOverflow(page);
  });

  test('full contributor mobile overflow contains only Prompter', async ({ page }) => {
    await page.setViewportSize({ width: 320, height: 800 });
    await stubSession(page, FULL_CONTRIBUTOR_PRINCIPAL);
    await mockBff(page);
    await page.goto('/');

    const more = page.getByRole('button', { name: 'More navigation' });
    await more.click();
    const panel = page.getByRole('region', { name: 'More navigation' });
    await expect(panel.getByRole('link', { name: 'Prompter' })).toBeVisible();
    await expect(panel.getByRole('link', { name: 'Review' })).toHaveCount(0);
    await expect(panel.getByRole('link', { name: 'Admin' })).toHaveCount(0);
    await expectNoHorizontalOverflow(page);
  });

  for (const width of [320, 412]) {
    test(`mobile layout at ${width}px never overflows horizontally`, async ({ page }) => {
      await page.setViewportSize({ width, height: 800 });
      await stubSession(page);
      await mockBff(page);
      await openAppFromShell(page, 'Dashboard');
      await expect(page.getByRole('heading', { name: 'Household & Chronicles' })).toBeVisible();

      await expectNoHorizontalOverflow(page);
      await expectHeaderBeforeMain(page);

      const sidebar = await boxFor(page, '.shell-sidebar');
      expect(sidebar.width).toBeLessThanOrEqual(width);
      expect(sidebar.y).toBeGreaterThan(700);
      await expect(page.getByRole('button', { name: 'More navigation' })).toBeVisible();
    });
  }

  for (const width of [768, 820]) {
    test(`tablet layout at ${width}px uses a compact rail with every destination`, async ({
      page,
    }) => {
      await page.setViewportSize({ width, height: 1000 });
      await stubSession(page);
      await mockBff(page);
      await openAppFromShell(page, 'Dashboard');
      await expect(page.getByRole('heading', { name: 'Household & Chronicles' })).toBeVisible();

      await expectNoHorizontalOverflow(page);
      await expectHeaderBeforeMain(page);

      const sidebar = await boxFor(page, '.shell-sidebar');
      expect(sidebar.width).toBeLessThanOrEqual(80);
      await expect(page.getByRole('button', { name: 'More navigation' })).toBeHidden();
      for (const label of ['Dashboard', 'Timeline', 'Capture', 'Prompter', 'Review', 'Admin']) {
        await expect(
          page
            .getByRole('navigation', { name: 'Main navigation' })
            .getByRole('link', { name: label }),
        ).toBeVisible();
      }
    });
  }

  for (const width of [1024, 1280]) {
    test(`desktop layout at ${width}px uses a persistent sidebar with every destination`, async ({
      page,
    }) => {
      await page.setViewportSize({ width, height: 900 });
      await stubSession(page);
      await mockBff(page);
      await openAppFromShell(page, 'Dashboard');
      await expect(page.getByRole('heading', { name: 'Household & Chronicles' })).toBeVisible();

      await expectNoHorizontalOverflow(page);
      await expectHeaderBeforeMain(page);

      const sidebar = await boxFor(page, '.shell-sidebar');
      expect(sidebar.width).toBeGreaterThanOrEqual(240);
      for (const label of ['Dashboard', 'Timeline', 'Capture', 'Prompter', 'Review', 'Admin']) {
        await expect(
          page
            .getByRole('navigation', { name: 'Main navigation' })
            .getByRole('link', { name: label }),
        ).toBeVisible();
      }
    });
  }

  test('long page titles and actions wrap at 320px without clipping', async ({ page }) => {
    await page.setViewportSize({ width: 320, height: 800 });
    await stubSession(page);
    await mockBff(page);
    await openAppFromShell(page, 'Dashboard');
    await expect(page.getByRole('heading', { name: 'Household & Chronicles' })).toBeVisible();

    const title = page.locator('.mw-page-title');
    await title.evaluate((element) => {
      element.textContent =
        'A very long chronicle title that must wrap instead of clipping or overflowing the page';
    });

    await expectNoHorizontalOverflow(page);
    const titleMetrics = await title.evaluate((element) => ({
      clientWidth: element.clientWidth,
      scrollWidth: element.scrollWidth,
      height: element.getBoundingClientRect().height,
    }));
    expect(titleMetrics.scrollWidth).toBeLessThanOrEqual(titleMetrics.clientWidth + 1);
    expect(titleMetrics.height).toBeGreaterThan(50);

    const actionsBox = await boxFor(page, '.mw-page-actions');
    expectBoxWithinViewport(actionsBox.x + actionsBox.width, 320);
  });

  test('long chronicle and account names truncate without overflow at 320px', async ({ page }) => {
    await page.setViewportSize({ width: 320, height: 800 });
    await stubSession(page, {
      userId: 'e2e-long-names',
      userDetails: 'Alexandria Montgomery Family Archivist',
      userRoles: ['authenticated', 'Owner'],
    });
    await mockBff(page, {
      chronicles: [
        {
          ...SAMPLE_CHRONICLE,
          name: 'The very long chronicle name for Mila and the whole family keepsake',
        },
      ],
    });
    await openAppFromShell(page, 'Dashboard');
    await expect(page.getByRole('heading', { name: 'Household & Chronicles' })).toBeVisible();

    await expectNoHorizontalOverflow(page);
    const chronicleBox = await boxFor(page, '.chronicle-name');
    expectBoxWithinViewport(chronicleBox.x + chronicleBox.width, 320);
    const userBox = await boxFor(page, '.user-name');
    expectBoxWithinViewport(userBox.x + userBox.width, 320);

    const chronicleStyles = await page.locator('.chronicle-name').evaluate((element) => ({
      overflow: getComputedStyle(element).overflow,
      textOverflow: getComputedStyle(element).textOverflow,
    }));
    expect(chronicleStyles).toEqual({ overflow: 'hidden', textOverflow: 'ellipsis' });
    const userStyles = await page.locator('.user-name').evaluate((element) => ({
      overflow: getComputedStyle(element).overflow,
      textOverflow: getComputedStyle(element).textOverflow,
    }));
    expect(userStyles).toEqual({ overflow: 'hidden', textOverflow: 'ellipsis' });
  });
});
