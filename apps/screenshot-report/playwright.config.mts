import { createCiReporters } from '@memorywell/web-lib-e2e';
import { nxE2EPreset } from '@nx/playwright/preset';
import { defineConfig, devices } from '@playwright/test';
import { join, resolve } from 'node:path';

const workspaceRoot = resolve(import.meta.dirname, '../..');
const serveScript = join(workspaceRoot, 'libs/web-lib-e2e/src/serve-dist.mjs');
const preset = nxE2EPreset(import.meta.dirname, { testDir: './e2e' });

export default defineConfig({
  ...preset,
  reporter: [...preset.reporter, ...createCiReporters(preset.outputDir)],
  use: {
    baseURL: 'http://localhost:4208',
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
  },
  projects: [{ name: 'Desktop Chrome', use: { ...devices['Desktop Chrome'] } }],
  webServer: {
    command: `${JSON.stringify(process.execPath)} ${JSON.stringify(serveScript)} dist/apps/screenshot-report/browser 4208`,
    url: 'http://localhost:4208',
    reuseExistingServer: process.env['E2E_REUSE_SERVER'] === '1',
    cwd: workspaceRoot,
  },
});
