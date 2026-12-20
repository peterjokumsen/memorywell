import { nxE2EPreset } from '@nx/playwright/preset';
import { defineConfig } from '@playwright/test';
import { resolve } from 'node:path';

const projectRoot = import.meta.dirname;

export default defineConfig({
  ...nxE2EPreset(projectRoot, { testDir: './e2e' }),
  use: {
    baseURL: 'http://localhost:7071',
    trace: 'retain-on-failure',
  },
  webServer: {
    command: 'func start --port 7071 --dotnet-isolated',
    url: 'http://localhost:7071/api/households',
    cwd: resolve(projectRoot),
    reuseExistingServer: false,
    env: {
      BFF_USE_IN_MEMORY_STORE: '1',
    },
  },
});
