import { nxE2EPreset } from '@nx/playwright/preset';
import { defineConfig, type ReporterDescription } from '@playwright/test';
import { dirname, join, resolve } from 'node:path';

const projectRoot = import.meta.dirname;
const preset = nxE2EPreset(projectRoot, { testDir: './e2e' });
const ciReporters: ReporterDescription[] = process.env.CI
  ? [['github'], ['junit', { outputFile: join(dirname(preset.outputDir), 'junit.xml') }]]
  : [];

export default defineConfig({
  ...preset,
  reporter: [...preset.reporter, ...ciReporters],
  use: {
    baseURL: 'http://localhost:7071',
    trace: 'retain-on-failure',
  },
  webServer: {
    command:
      'uv run --project .. --frozen --all-packages --group dev --no-build func start --port 7071',
    url: 'http://localhost:7071/api/households',
    cwd: resolve(projectRoot),
    reuseExistingServer: false,
    env: {
      FUNCTIONS_WORKER_RUNTIME: 'python',
      BFF_USE_IN_MEMORY_STORE: '1',
      DEPLOYMENT_ENVIRONMENT: 'dev',
      DEV_SYNTHETIC_USERS_ENABLED: 'true',
      BFF_E2E_INITIAL_OWNER_PROVIDER: 'aad',
      BFF_E2E_INITIAL_OWNER_USER_ID: 'e2e-owner-1',
      CORS_ALLOWED_ORIGINS: 'https://family.example',
    },
  },
});
