import { defineConfig, devices } from '@playwright/test';
import { existsSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';

export const SHELL_PORT = 4200;

export const REMOTE_PORTS = {
  'web-dashboard': 4201,
  'web-timeline': 4202,
  'web-capture': 4203,
  'web-chat': 4204,
  'web-review': 4205,
  'web-admin': 4206,
  'web-admin-invite-claim': 4207,
} as const;

export type RemoteName = keyof typeof REMOTE_PORTS;

function findWorkspaceRoot(start = process.cwd()): string {
  let current = resolve(start);
  while (!existsSync(join(current, 'pnpm-workspace.yaml'))) {
    const parent = dirname(current);
    if (parent === current) {
      throw new Error('Could not locate workspace root from ' + start);
    }
    current = parent;
  }
  return current;
}

const workspaceRoot = findWorkspaceRoot();
const serveScript = join(workspaceRoot, 'libs/web-lib-e2e/src/serve-dist.mjs');

function staticServer(project: string, port: number) {
  return {
    command: `node ${serveScript} dist/apps/${project}/browser ${port}`,
    url: `http://localhost:${port}`,
    reuseExistingServer: !process.env.CI,
    cwd: workspaceRoot,
  };
}

export function createWebE2eConfig(testDir: string, remote?: RemoteName) {
  const servers = [staticServer('web-shell', SHELL_PORT)];
  if (remote) {
    servers.push(staticServer(remote, REMOTE_PORTS[remote]));
  }
  return defineConfig({
    testDir,
    fullyParallel: true,
    forbidOnly: !!process.env.CI,
    retries: process.env.CI ? 2 : 0,
    reporter: [['list']],
    use: {
      baseURL: `http://localhost:${SHELL_PORT}`,
      trace: 'retain-on-failure',
    },
    projects: [{ name: 'chromium', use: { ...devices['Desktop Chrome'] } }],
    webServer: servers,
  });
}
