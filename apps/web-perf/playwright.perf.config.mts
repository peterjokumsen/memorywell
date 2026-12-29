import { defineConfig } from '@playwright/test';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { loadPerfConfig } from './src/config.ts';

const config = loadPerfConfig(process.env);
process.env['PERF_RUN_ID'] = config.runId;
process.env['PERF_OUTPUT_DIR'] = config.outputDir;

export default defineConfig({
  testDir: './e2e',
  testMatch: '**/*.perf.spec.ts',
  fullyParallel: false,
  workers: 1,
  retries: 0,
  timeout: config.idleWaitMs + config.navigationTimeoutMs * 4,
  expect: { timeout: config.actionTimeoutMs },
  outputDir: join(config.outputDir, 'test-output'),
  reporter: [
    ['list'],
    ['html', { outputFolder: join(config.outputDir, 'playwright-report'), open: 'never' }],
    [
      fileURLToPath(new URL('./src/report-reporter.ts', import.meta.url)),
      { outputDir: config.outputDir },
    ],
  ],
  use: {
    baseURL: config.baseUrl,
    viewport: { width: 1280, height: 800 },
    actionTimeout: config.actionTimeoutMs,
    navigationTimeout: config.navigationTimeoutMs,
    trace: 'off',
    screenshot: 'off',
    video: 'off',
    acceptDownloads: false,
  },
  projects: [{ name: 'chromium', use: { browserName: 'chromium' } }],
});
