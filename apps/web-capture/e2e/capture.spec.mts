import {
  expectNoHorizontalPageOverflow,
  expectNoTechnicalErrorDetails,
  mockBff,
  mockBffFailure,
  openAppFromShell,
  stubSession,
} from '@memorywell/web-lib-e2e';
import { expect, test } from '@playwright/test';

test.describe('capture', () => {
  test('owner submits a new memory for the active chronicle', async ({ page }) => {
    await stubSession(page);
    const { requests } = await mockBff(page);
    await openAppFromShell(page, 'Capture', { viaDashboard: true });

    await expect(page.getByRole('heading', { name: 'Capture a Memory' })).toBeVisible();
    await expect(page.locator('.capture-context')).toContainText('Mila');
    await page.locator('input[name="alias"]').fill('Nana');
    await expect(page.locator('.capture-context')).toContainText('Nana');
    await page.locator('textarea[name="text"]').fill('We flew kites at the beach.');
    await page.getByRole('button', { name: 'Save Memory' }).click();

    await expect(page.getByText('Memory saved to chronicle.')).toBeVisible();
    await expect(page.locator('textarea[name="text"]')).toHaveValue('');
    await expect(page.locator('input[name="alias"]')).toHaveValue('Nana');
    await expect(page.locator('textarea[name="text"]')).not.toHaveAttribute('aria-invalid', 'true');
    await expect(page.locator('.field-error')).toHaveCount(0);
    const createRequest = requests.find(
      (request) => request.method === 'POST' && request.path === '/api/memories',
    );
    expect(createRequest?.body).toMatchObject({
      chronicleId: 'chronicle-1',
      contributorId: 'contributor-1',
      alias: 'Nana',
      text: 'We flew kites at the beach.',
    });
  });

  test('uploads optional voice and photo media after saving the memory', async ({ page }) => {
    await stubSession(page);
    const { requests } = await mockBff(page);
    await openAppFromShell(page, 'Capture', { viaDashboard: true });

    await page.locator('input[name="alias"]').fill('Nana');
    await page.locator('textarea[name="text"]').fill('A voice memory with a photo.');
    await page.locator('#capture-voice').setInputFiles({
      name: 'voice.mp3',
      mimeType: 'audio/mpeg',
      buffer: Buffer.from([0x49, 0x44, 0x33, 0x00]),
    });
    await page.locator('#capture-photo').setInputFiles({
      name: 'photo.png',
      mimeType: 'image/png',
      buffer: Buffer.from([0x89, 0x50, 0x4e, 0x47]),
    });
    await page.getByRole('button', { name: 'Save Memory' }).click();

    await expect(
      page.getByText('Memory saved with voice note queued for transcription and photo.'),
    ).toBeVisible();
    const uploads = requests.filter(
      (request) => request.method === 'POST' && request.path === '/api/uploads',
    );
    expect(uploads).toHaveLength(2);
  });

  test('blank memory is rejected with field-specific feedback without calling the BFF', async ({
    page,
  }) => {
    await stubSession(page);
    const { requests } = await mockBff(page);
    await openAppFromShell(page, 'Capture', { viaDashboard: true });

    await page.getByRole('button', { name: 'Save Memory' }).click();

    await expect(page.getByText('Please fix the highlighted fields.')).toBeVisible();
    await expect(page.getByText('Write a few words to save this memory.')).toBeVisible();
    await expect(page.getByText('Enter a display alias')).toHaveCount(0);
    expect(
      requests.some((request) => request.method === 'POST' && request.path === '/api/memories'),
    ).toBe(false);
  });

  test('allows a second capture after a confirmed save without a stale error', async ({ page }) => {
    await stubSession(page);
    const { requests } = await mockBff(page);
    await openAppFromShell(page, 'Capture', { viaDashboard: true });

    await page.locator('input[name="alias"]').fill('Nana');
    await page.locator('textarea[name="text"]').fill('First saved memory.');
    await page.getByRole('button', { name: 'Save Memory' }).click();
    await expect(page.getByText('Memory saved to chronicle.')).toBeVisible();
    await page.locator('textarea[name="text"]').fill('Second saved memory.');
    await page.getByRole('button', { name: 'Save Memory' }).click();
    await expect(page.getByText('Memory saved to chronicle.')).toBeVisible();
    await expect(page.locator('textarea[name="text"]')).toHaveValue('');
    expect(
      requests.filter((request) => request.method === 'POST' && request.path === '/api/memories'),
    ).toHaveLength(2);
  });

  test('preserves an unfinished draft across navigation until sign-out', async ({ page }) => {
    await stubSession(page);
    await mockBff(page);
    await openAppFromShell(page, 'Capture', { viaDashboard: true });

    await page.locator('textarea[name="text"]').fill('Remember the kite string tangle.');
    await page.locator('nav a[href="/dashboard"]').first().click();
    await page.getByRole('link', { name: 'Capture Memory' }).click();
    await expect(page.locator('textarea[name="text"]')).toHaveValue(
      'Remember the kite string tangle.',
    );

    const draftKeys = await page.evaluate(() => Object.keys(sessionStorage));
    expect(draftKeys.some((key) => key.startsWith('mw-memory-draft:'))).toBe(true);
  });

  test('capture layout does not overflow at 320px', async ({ page }) => {
    await page.setViewportSize({ width: 320, height: 800 });
    await stubSession(page);
    await mockBff(page);
    await openAppFromShell(page, 'Capture', { viaDashboard: true });
    await expect(page.getByRole('heading', { name: 'Capture a Memory' })).toBeVisible();
    await expectNoHorizontalPageOverflow(page);
  });

  test('saving failure shows a friendly error without technical details', async ({ page }) => {
    await stubSession(page);
    await mockBff(page);
    await mockBffFailure(page, '/api/memories', { method: 'POST', status: 503 });
    await openAppFromShell(page, 'Capture', { viaDashboard: true });

    await page.locator('input[name="alias"]').fill('Nana');
    await page.locator('textarea[name="text"]').fill('We flew kites at the beach.');
    await page.getByRole('button', { name: 'Save Memory' }).click();

    const banner = page.locator('.mw-banner--error');
    await expect(banner).toContainText(
      'Something went wrong on our end. Please try again in a moment.',
    );
    await expectNoTechnicalErrorDetails(banner);
  });
});
