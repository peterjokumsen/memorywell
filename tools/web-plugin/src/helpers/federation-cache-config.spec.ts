import { existsSync, readdirSync, readFileSync } from 'node:fs';
import { join, relative, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';

interface AngularConfig {
  projects: Record<
    string,
    {
      architect: Record<
        string,
        {
          builder?: string;
          options?: {
            cachePath?: string;
          };
        }
      >;
    }
  >;
}

const workspaceRoot = fileURLToPath(new URL('../../../../', import.meta.url));
const appsDir = join(workspaceRoot, 'apps');
const scannedRoots = ['apps', 'libs'].map((dir) => join(workspaceRoot, dir));

describe('Native Federation cache configuration', () => {
  it('keeps every federated app cache outside the apps and libs scan roots', () => {
    const appNames = readdirSync(appsDir, { withFileTypes: true })
      .filter(
        (entry) =>
          entry.isDirectory() &&
          existsSync(join(appsDir, entry.name, 'angular.json')) &&
          existsSync(join(appsDir, entry.name, 'federation.config.js')),
      )
      .map((entry) => entry.name);

    expect(appNames.length).toBeGreaterThan(0);
    const cachePaths = new Set<string>();

    for (const app of appNames) {
      const config = JSON.parse(
        readFileSync(join(appsDir, app, 'angular.json'), 'utf8'),
      ) as AngularConfig;
      const project = config.projects[app];
      expect(project, `${app} project config`).toBeDefined();

      for (const target of ['build', 'serve']) {
        const architect = project.architect[target];
        expect(architect?.builder, `${app}:${target} builder`).toBe(
          '@angular-architects/native-federation:build',
        );
        const cachePath = architect?.options?.cachePath;
        if (!cachePath) {
          throw new Error(`Expected ${app}:${target} to define a Native Federation cachePath`);
        }

        const resolved = resolve(join(appsDir, app), cachePath);
        for (const scanned of scannedRoots) {
          expect(
            relative(scanned, resolved).startsWith('..'),
            `${app}:${target} cachePath must be outside ${relative(workspaceRoot, scanned)}`,
          ).toBe(true);
        }
        cachePaths.add(resolved);
      }
    }

    expect(cachePaths.size).toBe(appNames.length);
  });
});
