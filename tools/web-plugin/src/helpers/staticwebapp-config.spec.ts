import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';

interface StaticWebAppConfig {
  globalHeaders?: Record<string, string>;
  routes?: Array<{ route: string; headers?: Record<string, string> }>;
  navigationFallback?: { rewrite?: string; exclude?: string[] };
}

const workspaceRoot = fileURLToPath(new URL('../../../../', import.meta.url));

function readWorkspaceFile(relativePath: string): string {
  return readFileSync(join(workspaceRoot, relativePath), 'utf8');
}

describe('web-shell startup and caching configuration', () => {
  it('bootstraps immediately without awaiting federation or session initialization', () => {
    const main = readWorkspaceFile('apps/web-shell/src/main.ts');
    const bootstrap = readWorkspaceFile('apps/web-shell/src/bootstrap.ts');
    const appConfig = readWorkspaceFile('apps/web-shell/src/app/app.config.ts');

    expect(main).toContain('ensureHostFederation');
    expect(main).not.toContain('federation.manifest');
    expect(appConfig).not.toContain('provideAppInitializer');
    expect(appConfig).not.toContain('loadSession');
    expect(bootstrap).toContain('bootstrapApplication(App, appConfig)');
  });

  it('caches only immutable hashed shell assets and keeps fresh entry/API responses', () => {
    const config = JSON.parse(
      readWorkspaceFile('apps/web-shell/public/staticwebapp.config.json'),
    ) as StaticWebAppConfig;

    expect(config.globalHeaders?.['Cache-Control']).toBe('no-cache, must-revalidate');
    const routes = new Map(config.routes?.map((entry) => [entry.route, entry.headers ?? {}]));
    expect(routes.get('/*.{js,css}')?.['Cache-Control']).toBe(
      'public, max-age=31536000, immutable',
    );
    expect(routes.get('/*.{woff2,woff}')?.['Cache-Control']).toBe(
      'public, max-age=31536000, immutable',
    );
    expect(routes.get('/federation.manifest*.json')?.['Cache-Control']).toBe(
      'no-cache, must-revalidate',
    );
    expect(routes.get('/index.html')?.['Cache-Control']).toBe('no-cache, must-revalidate');
    expect(routes.get('/api/*')?.['Cache-Control']).toBe('no-store');
    expect(routes.get('/.auth/*')?.['Cache-Control']).toBe('no-store');
    expect(config.navigationFallback?.rewrite).toBe('/index.html');
    expect(config.navigationFallback?.exclude).toEqual(
      expect.arrayContaining([
        '/api/*',
        '/.auth/*',
        '/federation.manifest*.json',
        '/robots.txt',
        '/*.{css,js,json,ico,png,svg,woff2,woff}',
      ]),
    );
  });

  it('provides a valid public-landing-only robots policy and landing metadata', () => {
    const robots = readWorkspaceFile('apps/web-shell/public/robots.txt');
    const index = readWorkspaceFile('apps/web-shell/src/index.html');

    expect(robots).toMatch(/^User-agent: \*$/m);
    expect(robots).toMatch(/^Allow: \/\$$/m);
    expect(robots).toMatch(/^Disallow: \/$/m);
    expect(index).toMatch(/<meta\s+name="description"/);
    expect(index).toContain('content="MemoryWell is a private family keepsake');
    expect(index).not.toMatch(/fonts\.(googleapis|gstatic)\.com/);
  });
});
