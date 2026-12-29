import { existsSync, readdirSync, readFileSync } from 'node:fs';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';

interface AngularConfig {
  projects: Record<
    string,
    {
      architect: {
        esbuild?: {
          configurations?: {
            production?: {
              optimization?: {
                scripts?: boolean;
                styles?: boolean;
                fonts?: boolean | { inline?: boolean };
              };
            };
          };
        };
        build?: {
          configurations?: {
            production?: {
              optimization?: {
                scripts?: boolean;
                styles?: boolean;
                fonts?: boolean | { inline?: boolean };
              };
            };
          };
        };
      };
    }
  >;
}

const appsDir = join(fileURLToPath(new URL('../../../../', import.meta.url)), 'apps');

describe('Web font optimization configuration', () => {
  it('does not load third-party web fonts from app entrypoints', () => {
    const appNames = readdirSync(appsDir, { withFileTypes: true })
      .filter(
        (entry) => entry.isDirectory() && existsSync(join(appsDir, entry.name, 'angular.json')),
      )
      .map((entry) => entry.name);

    for (const app of appNames) {
      const indexHtml = readFileSync(join(appsDir, app, 'src', 'index.html'), 'utf8');
      expect(indexHtml, `${app} index.html`).not.toMatch(/fonts\.(googleapis|gstatic)\.com/);
      expect(indexHtml, `${app} index.html`).not.toMatch(/<link[^>]+rel=["']preconnect["']/i);
    }
  });

  it('uses a self-hosted Fontsource Roboto package instead of CDN fonts', () => {
    const root = fileURLToPath(new URL('../../../../', import.meta.url));
    const packageJson = JSON.parse(readFileSync(join(root, 'package.json'), 'utf8')) as {
      dependencies?: Record<string, string>;
    };
    const theme = readFileSync(join(root, 'libs/web-lib-ui/src/styles/_theme.scss'), 'utf8');
    expect(packageJson.dependencies?.['@fontsource-variable/roboto']).toBeDefined();
    expect(packageJson.dependencies?.['@fontsource/roboto']).toBeUndefined();
    expect(theme).toContain("@use '@fontsource-variable/roboto/wght.css';");
    expect(theme).not.toMatch(/fonts\.(googleapis|gstatic)\.com|https?:\/\//);
    const license = readFileSync(join(root, 'apps/web-shell/public/roboto-OFL-1.1.txt'), 'utf8');
    expect(license).toContain('Copyright 2011 The Roboto Project Authors');
    expect(license).toContain('SIL OPEN FONT LICENSE Version 1.1');
  });

  it('disables production font inlining for every app so offline builds succeed', () => {
    const appNames = readdirSync(appsDir, { withFileTypes: true })
      .filter(
        (entry) => entry.isDirectory() && existsSync(join(appsDir, entry.name, 'angular.json')),
      )
      .map((entry) => entry.name);

    expect(appNames.length).toBeGreaterThan(0);

    for (const app of appNames) {
      const config = JSON.parse(
        readFileSync(join(appsDir, app, 'angular.json'), 'utf8'),
      ) as AngularConfig;
      const architect = config.projects[app]?.architect;
      const optimization =
        architect?.esbuild?.configurations?.production?.optimization ??
        architect?.build?.configurations?.production?.optimization;

      expect(optimization, `${app} production optimization`).toBeDefined();
      expect(optimization?.scripts, `${app} script optimization`).toBe(true);
      expect(optimization?.styles, `${app} style optimization`).toBe(true);
      expect(optimization?.fonts, `${app} font inlining`).toBe(false);
    }
  });
});
