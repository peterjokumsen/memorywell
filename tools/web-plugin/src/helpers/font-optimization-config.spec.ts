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
