import { nxE2EPreset } from '@nx/playwright/preset';
import { defineConfig, devices, type ReporterDescription } from '@playwright/test';
import { readFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';

export const SHELL_PORT = 4200;

const workspaceRoot = resolve(import.meta.dirname, '../../..');
const serveScript = join(workspaceRoot, 'libs/web-lib-e2e/src/serve-dist.mjs');
const manifestPath = join(workspaceRoot, 'apps/web-shell/public/federation.manifest.json');

export type RemoteName =
  | 'web-dashboard'
  | 'web-timeline'
  | 'web-capture'
  | 'web-chat'
  | 'web-review'
  | 'web-admin'
  | 'web-admin-invite-claim';

export type WebAppName = 'web-shell' | RemoteName;

const manifest = JSON.parse(readFileSync(manifestPath, 'utf8')) as Record<RemoteName, string>;
export const REMOTE_PORTS = Object.fromEntries(
  Object.entries(manifest).map(([name, remoteEntryUrl]) => [
    name,
    Number(new URL(remoteEntryUrl).port),
  ]),
) as Record<RemoteName, number>;

function staticServer(project: string, port: number) {
  return {
    command: `${JSON.stringify(process.execPath)} ${JSON.stringify(serveScript)} dist/apps/${project}/browser ${port}`,
    url: `http://localhost:${port}`,
    reuseExistingServer: process.env.E2E_REUSE_SERVER === '1',
    cwd: workspaceRoot,
  };
}

export const SCREENSHOTS_ENV = 'WEB_E2E_SCREENSHOTS';

const screenshotSpecPattern = /\.screenshots\.spec\.mts$/;

export function createCiReporters(testOutputDir: string): ReporterDescription[] {
  if (!process.env.CI) {
    return [];
  }
  return [['github'], ['junit', { outputFile: join(dirname(testOutputDir), 'junit.xml') }]];
}

export function createWebE2eConfig(
  app: WebAppName,
  configDir: string,
  options: { includeDashboard?: boolean } = {},
) {
  const preset = nxE2EPreset(configDir, { testDir: './e2e' });
  const servers = [staticServer('web-shell', SHELL_PORT)];
  if (app !== 'web-shell') {
    servers.push(staticServer(app, REMOTE_PORTS[app]));
  }
  if (options.includeDashboard && app !== 'web-shell' && app !== 'web-dashboard') {
    servers.push(staticServer('web-dashboard', REMOTE_PORTS['web-dashboard']));
  }
  return defineConfig({
    ...preset,
    reporter: [...preset.reporter, ...createCiReporters(preset.outputDir)],
    use: {
      baseURL: `http://localhost:${SHELL_PORT}`,
      trace: 'retain-on-failure',
      screenshot: 'only-on-failure',
    },
    projects: [
      { name: 'Desktop Chrome', use: { ...devices['Desktop Chrome'] } },
      {
        name: 'iPad (gen 7)',
        testMatch: screenshotSpecPattern,
        use: { ...devices['iPad (gen 7)'], browserName: 'chromium' },
      },
      {
        name: 'Pixel 7',
        testMatch: screenshotSpecPattern,
        use: { ...devices['Pixel 7'], browserName: 'chromium' },
      },
    ],
    webServer: servers,
  });
}
