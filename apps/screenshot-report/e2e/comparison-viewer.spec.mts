import { expect, test, type Page } from '@playwright/test';

const SLIDER_LABEL = 'Overlay reveal position';
const SHOT_KEY = 'web/web-dashboard/desktop-chrome/populated';
const TALL = { width: 1500, height: 4200 };

const MANIFEST = {
  schemaVersion: 1,
  generatedAt: '2026-12-24T00:00:00Z',
  baseline: { label: 'synthetic nightly baseline' },
  capture: { status: 'succeeded', scope: 'full', complete: true, apps: ['web-dashboard'] },
  summary: { changed: 1, new: 0, removed: 0, unchanged: 0, total: 1 },
  entries: [
    {
      platform: 'web',
      app: 'web-dashboard',
      device: 'desktop-chrome',
      state: 'populated',
      status: 'changed',
      images: {
        current: 'images/current/web-dashboard/desktop-chrome/populated.svg',
        previous: 'images/previous/web-dashboard/desktop-chrome/populated.svg',
        diff: 'images/diff/web-dashboard/desktop-chrome/populated.svg',
      },
      diffPixels: 1200,
      comparisonPixels: TALL.width * TALL.height,
    },
  ],
};

function syntheticScreenshot(kind: 'current' | 'previous' | 'diff'): string {
  const palette = {
    current: ['#dbeafe', '#93c5fd', '#3b82f6', '#1d4ed8'],
    previous: ['#dcfce7', '#86efac', '#22c55e', '#15803d'],
    diff: ['#fae8ff', '#f0abfc', '#d946ef', '#86198f'],
  }[kind];
  const bandHeight = TALL.height / 4;
  const bands = palette
    .map(
      (color, index) =>
        `<rect x="0" y="${index * bandHeight}" width="${TALL.width}" height="${bandHeight}" fill="${color}" />`,
    )
    .join('');
  return `<svg xmlns="http://www.w3.org/2000/svg" width="${TALL.width}" height="${TALL.height}" viewBox="0 0 ${TALL.width} ${TALL.height}">${bands}<text x="80" y="200" font-size="120" fill="#111827">${kind} top</text><text x="80" y="2100" font-size="120" fill="#111827">${kind} middle</text><text x="80" y="4050" font-size="120" fill="#111827">${kind} bottom</text></svg>`;
}

async function installFixtures(page: Page): Promise<void> {
  await page.route('**/manifest.json', (route) =>
    route.fulfill({ contentType: 'application/json', body: JSON.stringify(MANIFEST) }),
  );
  await page.route('**/images/**', (route) => {
    const pathname = new URL(route.request().url()).pathname;
    const kind = pathname.includes('/current/')
      ? 'current'
      : pathname.includes('/diff/')
        ? 'diff'
        : 'previous';
    return route.fulfill({ contentType: 'image/svg+xml', body: syntheticScreenshot(kind) });
  });
}

async function openViewer(page: Page, mode: 'overlay' | 'side-by-side' | 'diff'): Promise<void> {
  const query = new URLSearchParams({ shot: SHOT_KEY, mode });
  await page.goto(`/?${query.toString()}`);
  await expect(page.getByTestId('lightbox')).toBeVisible();
  await expect(page.locator('.viewer-stage')).toBeVisible();
  await expect
    .poll(() =>
      page
        .locator('.viewer-image')
        .evaluateAll(
          (images, expectedHeight) =>
            images.every(
              (image) =>
                (image as HTMLImageElement).complete &&
                (image as HTMLImageElement).naturalHeight === expectedHeight,
            ),
          TALL.height,
        ),
    )
    .toBe(true);
}

type Rect = {
  left: number;
  top: number;
  right: number;
  bottom: number;
  width: number;
  height: number;
};

async function snapshot(page: Page): Promise<{
  viewport: { width: number; height: number };
  pageOverflow: boolean;
  content: Rect | null;
  controls: Rect | null;
  slider: Rect | null;
  stage: Rect | null;
  stageScroll: {
    scrollTop: number;
    scrollLeft: number;
    scrollHeight: number;
    clientHeight: number;
    scrollWidth: number;
    clientWidth: number;
  } | null;
}> {
  return page.evaluate(() => {
    const rect = (selector: string): Rect | null => {
      const element = document.querySelector(selector);
      if (!element) return null;
      const box = element.getBoundingClientRect();
      return {
        left: box.left,
        top: box.top,
        right: box.right,
        bottom: box.bottom,
        width: box.width,
        height: box.height,
      };
    };
    const stage = document.querySelector<HTMLElement>('.viewer-stage');
    return {
      viewport: { width: window.innerWidth, height: window.innerHeight },
      pageOverflow: document.documentElement.scrollWidth > window.innerWidth,
      content: rect('.lightbox-content'),
      controls: rect('[data-testid="overlay-controls"]'),
      slider: rect('input[type="range"]'),
      stage: rect('.viewer-stage'),
      stageScroll: stage
        ? {
            scrollTop: stage.scrollTop,
            scrollLeft: stage.scrollLeft,
            scrollHeight: stage.scrollHeight,
            clientHeight: stage.clientHeight,
            scrollWidth: stage.scrollWidth,
            clientWidth: stage.clientWidth,
          }
        : null,
    };
  });
}

async function expectPinned(
  page: Page,
  options: { scrollable?: boolean; horizontallyScrollable?: boolean } = {},
): Promise<Awaited<ReturnType<typeof snapshot>>> {
  const state = await snapshot(page);
  expect(state.pageOverflow).toBe(false);
  expect(state.content).not.toBeNull();
  expect(state.controls).not.toBeNull();
  expect(state.slider).not.toBeNull();
  expect(state.stage).not.toBeNull();
  expect(state.stageScroll).not.toBeNull();
  const content = state.content!;
  const controls = state.controls!;
  const slider = state.slider!;
  const stage = state.stage!;
  const viewport = state.viewport;

  expect(slider.left).toBeGreaterThanOrEqual(Math.max(0, content.left) - 1);
  expect(slider.right).toBeLessThanOrEqual(Math.min(viewport.width, content.right) + 1);
  expect(slider.top).toBeGreaterThanOrEqual(Math.max(0, content.top) - 1);
  expect(slider.bottom).toBeLessThanOrEqual(Math.min(viewport.height, content.bottom) + 1);
  expect(slider.left).toBeGreaterThanOrEqual(controls.left - 1);
  expect(slider.right).toBeLessThanOrEqual(controls.right + 1);
  expect(controls.bottom).toBeLessThanOrEqual(stage.top + 1);
  expect(stage.height).toBeGreaterThan(24);
  expect(stage.top).toBeGreaterThanOrEqual(Math.max(0, content.top) - 1);
  expect(stage.bottom).toBeLessThanOrEqual(Math.min(viewport.height, content.bottom) + 1);
  expect(controls.bottom <= stage.top).toBe(true);

  if (options.scrollable) {
    expect(state.stageScroll!.scrollHeight).toBeGreaterThan(state.stageScroll!.clientHeight);
  }
  if (options.horizontallyScrollable) {
    expect(state.stageScroll!.scrollWidth).toBeGreaterThan(state.stageScroll!.clientWidth);
  }
  return state;
}

async function scrollStage(
  page: Page,
  horizontalFraction: number,
  verticalFraction: number,
): Promise<{ scrollLeft: number; scrollTop: number; maxLeft: number; maxTop: number }> {
  return page.locator('.viewer-stage').evaluate(
    (element, [fractionX, fractionY]) => {
      const maxLeft = Math.max(0, element.scrollWidth - element.clientWidth);
      const maxTop = Math.max(0, element.scrollHeight - element.clientHeight);
      element.scrollLeft = Math.round(maxLeft * fractionX);
      element.scrollTop = Math.round(maxTop * fractionY);
      element.dispatchEvent(new Event('scroll'));
      return { scrollLeft: element.scrollLeft, scrollTop: element.scrollTop, maxLeft, maxTop };
    },
    [horizontalFraction, verticalFraction] as const,
  );
}

async function clipPercent(page: Page): Promise<number> {
  const clipPath = await page
    .locator('.overlay-layer--current')
    .evaluate((element) => (element as HTMLElement).style.clipPath);
  const percentages = [...clipPath.matchAll(/(\d+(?:\.\d+)?)%/g)].map((match) => Number(match[1]));
  return percentages.at(-1) ?? Number.NaN;
}

async function expectSliderUpdates(page: Page, expected: number): Promise<void> {
  await expect.poll(() => clipPercent(page)).toBe(expected);
}

function parseRgb(value: string): [number, number, number] {
  const match = value.match(/rgba?\((\d+),\s*(\d+),\s*(\d+)/);
  if (!match) throw new Error(`Unsupported color value: ${value}`);
  return [Number(match[1]), Number(match[2]), Number(match[3])];
}

function relativeLuminance([red, green, blue]: [number, number, number]): number {
  const channels = [red, green, blue].map((channel) => {
    const value = channel / 255;
    return value <= 0.03928 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2];
}

function contrastRatio(left: string, right: string): number {
  const lighter = Math.max(relativeLuminance(parseRgb(left)), relativeLuminance(parseRgb(right)));
  const darker = Math.min(relativeLuminance(parseRgb(left)), relativeLuminance(parseRgb(right)));
  return (lighter + 0.05) / (darker + 0.05);
}

test.describe('comparison viewer overlay control', () => {
  test('keeps the reveal slider pinned while tall and wide screenshots scroll, zoom and resize', async ({
    page,
  }) => {
    await page.setViewportSize({ width: 1280, height: 800 });
    await installFixtures(page);
    await openViewer(page, 'overlay');
    const slider = page.getByLabel(SLIDER_LABEL);

    await expect(slider).toHaveCount(1);
    await expect(slider).toHaveValue('50');
    await expect(page.getByTestId('overlay-controls').locator('input[type="range"]')).toHaveCount(
      1,
    );
    await expectPinned(page, { scrollable: true });

    for (const fraction of [0, 0.5, 1]) {
      const scrolled = await scrollStage(page, 0, fraction);
      expect(scrolled.maxTop).toBeGreaterThan(0);
      if (fraction === 0.5) expect(scrolled.scrollTop).toBeGreaterThan(0);
      await expectPinned(page, { scrollable: true });
    }

    const bottomScroll = await snapshot(page);
    await slider.focus();
    await page.keyboard.press('ArrowRight');
    await expect.poll(() => slider.inputValue()).toBe('51');
    await expectSliderUpdates(page, 51);
    const afterKeyboard = await snapshot(page);
    expect(afterKeyboard.stageScroll!.scrollTop).toBe(bottomScroll.stageScroll!.scrollTop);
    expect(new URL(page.url()).searchParams.get('mode')).toBe('overlay');

    await page.getByRole('button', { name: 'Zoom in' }).click();
    await expect(page.locator('.viewer-zoom')).toHaveText('1.25×');
    await expectPinned(page, { scrollable: true });
    const beforeDrag = await snapshot(page);
    const sliderBox = await slider.boundingBox();
    expect(sliderBox).not.toBeNull();
    await page.mouse.move(
      sliderBox!.x + sliderBox!.width * 0.55,
      sliderBox!.y + sliderBox!.height / 2,
    );
    await page.mouse.down();
    await page.mouse.move(
      sliderBox!.x + sliderBox!.width * 0.25,
      sliderBox!.y + sliderBox!.height / 2,
      { steps: 5 },
    );
    await page.mouse.up();
    const draggedValue = Number(await slider.inputValue());
    expect(draggedValue).toBeLessThan(51);
    await expectSliderUpdates(page, draggedValue);
    const afterDrag = await snapshot(page);
    expect(afterDrag.stageScroll!.scrollTop).toBe(beforeDrag.stageScroll!.scrollTop);
    expect(afterDrag.stageScroll!.scrollLeft).toBe(beforeDrag.stageScroll!.scrollLeft);
    await expect(page.locator('.overlay-layer img').first()).toHaveAttribute(
      'style',
      /translate\(0px, 0px\) scale\(1\.25\)/,
    );
    await expect(page.getByTestId('lightbox')).toBeVisible();

    await page.getByRole('button', { name: 'Actual size' }).click();
    await expect(page.getByRole('button', { name: 'Actual size' })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
    await expect(page.locator('.viewer-stage')).toHaveClass(/viewer-stage--actual/);
    await expect(page.locator('.overlay-stage--actual')).toHaveCount(1);
    await expectPinned(page, { scrollable: true, horizontallyScrollable: true });
    await scrollStage(page, 1, 1);
    await expectPinned(page, { scrollable: true, horizontallyScrollable: true });
    await scrollStage(page, 0, 0);
    await expectPinned(page, { scrollable: true, horizontallyScrollable: true });

    await page.getByRole('button', { name: 'Fit to screen' }).click();
    await expect(page.locator('.viewer-stage')).not.toHaveClass(/viewer-stage--actual/);
    await expectPinned(page, { scrollable: true });
    await expect(page.locator('.viewer-image--actual')).toHaveCount(0);

    await page.getByRole('button', { name: 'Full screen' }).click();
    await expect.poll(() => page.evaluate(() => Boolean(document.fullscreenElement))).toBe(true);
    await expectPinned(page, { scrollable: true });
    await scrollStage(page, 0, 1);
    await expectPinned(page, { scrollable: true });
  });

  test('keeps the slider visible on narrow and short viewports and during keyboard focus', async ({
    page,
  }) => {
    await page.setViewportSize({ width: 360, height: 640 });
    await installFixtures(page);
    await openViewer(page, 'overlay');
    await expectPinned(page, { scrollable: true });
    await scrollStage(page, 0, 1);
    await expectPinned(page, { scrollable: true });

    await page.setViewportSize({ width: 640, height: 360 });
    await expectPinned(page, { scrollable: true });
    await scrollStage(page, 0, 0);
    await expectPinned(page, { scrollable: true });

    let focused = '';
    for (let index = 0; index < 40 && focused !== SLIDER_LABEL; index += 1) {
      await page.keyboard.press('Tab');
      focused = await page.evaluate(() => document.activeElement?.getAttribute('aria-label') ?? '');
    }
    expect(focused).toBe(SLIDER_LABEL);
    const focusStyle = await page.getByLabel(SLIDER_LABEL).evaluate((element) => {
      const style = getComputedStyle(element);
      return {
        focusVisible: element.matches(':focus-visible'),
        outlineStyle: style.outlineStyle,
        outlineWidth: parseFloat(style.outlineWidth),
      };
    });
    expect(focusStyle.focusVisible).toBe(true);
    expect(focusStyle.outlineStyle).not.toBe('none');
    expect(focusStyle.outlineWidth).toBeGreaterThanOrEqual(2);
    await page.keyboard.press('ArrowLeft');
    await expect(page.getByLabel(SLIDER_LABEL)).toHaveValue('49');
    await expectPinned(page);
  });

  test('supports touch dragging on a mobile viewport in light and dark themes', async ({
    browser,
  }) => {
    const light = await browser.newContext({
      viewport: { width: 390, height: 760 },
      hasTouch: true,
      isMobile: true,
      colorScheme: 'light',
    });
    const dark = await browser.newContext({
      viewport: { width: 390, height: 760 },
      hasTouch: true,
      isMobile: true,
      colorScheme: 'dark',
    });
    const lightPage = await light.newPage();
    const darkPage = await dark.newPage();
    await installFixtures(lightPage);
    await installFixtures(darkPage);
    await openViewer(lightPage, 'overlay');
    await openViewer(darkPage, 'overlay');

    await expect
      .poll(() =>
        lightPage.evaluate(() => document.documentElement.getAttribute('data-report-theme')),
      )
      .toBe('light');
    await expect
      .poll(() =>
        darkPage.evaluate(() => document.documentElement.getAttribute('data-report-theme')),
      )
      .toBe('dark');
    await expectPinned(lightPage, { scrollable: true });
    await expectPinned(darkPage, { scrollable: true });

    const themeStyles = await Promise.all(
      [lightPage, darkPage].map((target) =>
        target.evaluate(() => {
          const strip = document.querySelector('.overlay-control-strip')!;
          const label = document.querySelector('.overlay-slider')!;
          return {
            background: getComputedStyle(strip).backgroundColor,
            foreground: getComputedStyle(label).color,
          };
        }),
      ),
    );
    expect(themeStyles[0].background).not.toBe(themeStyles[1].background);
    for (const style of themeStyles) {
      expect(contrastRatio(style.foreground, style.background)).toBeGreaterThanOrEqual(4.5);
    }

    const slider = lightPage.getByLabel(SLIDER_LABEL);
    const sliderBox = await slider.boundingBox();
    expect(sliderBox).not.toBeNull();
    const client = await light.newCDPSession(lightPage);
    const y = sliderBox!.y + sliderBox!.height / 2;
    const startX = sliderBox!.x + sliderBox!.width * 0.55;
    const endX = sliderBox!.x + sliderBox!.width * 0.3;
    await client.send('Input.dispatchTouchEvent', {
      type: 'touchStart',
      touchPoints: [{ x: startX, y }],
    });
    for (let step = 1; step <= 4; step += 1) {
      await client.send('Input.dispatchTouchEvent', {
        type: 'touchMove',
        touchPoints: [{ x: startX + ((endX - startX) * step) / 4, y }],
      });
    }
    await client.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] });
    const touchedValue = Number(await slider.inputValue());
    expect(touchedValue).toBeLessThan(50);
    await expectSliderUpdates(lightPage, touchedValue);
    await expect(lightPage.locator('.overlay-layer img').first()).toHaveAttribute(
      'style',
      /translate\(0px, 0px\) scale\(1\)/,
    );
    await expect(lightPage.getByTestId('lightbox')).toBeVisible();
    await expectPinned(lightPage, { scrollable: true });

    await light.close();
    await dark.close();
  });

  test('keeps non-overlay modes free of a reveal slider while their image region scrolls', async ({
    page,
  }) => {
    await page.setViewportSize({ width: 1280, height: 800 });
    await installFixtures(page);
    await openViewer(page, 'side-by-side');
    await expect(page.locator('.viewer-image')).toHaveCount(2);
    await expect(page.getByLabel(SLIDER_LABEL)).toHaveCount(0);
    await expect(page.getByTestId('overlay-controls')).toHaveCount(0);
    const scrolled = await scrollStage(page, 0, 1);
    expect(scrolled.maxTop).toBeGreaterThan(0);
    const state = await snapshot(page);
    expect(state.pageOverflow).toBe(false);
    expect(state.stage!.height).toBeGreaterThan(40);
    await expect(page.getByRole('button', { name: 'Zoom in' })).toBeInViewport();

    await page.getByTestId('lightbox').getByRole('button', { name: 'Pixel diff' }).click();
    await expect(page.getByLabel(SLIDER_LABEL)).toHaveCount(0);
    await expect(page.locator('.viewer-image')).toHaveCount(1);
    await expect(page.getByTestId('lightbox')).toBeVisible();
  });
});
