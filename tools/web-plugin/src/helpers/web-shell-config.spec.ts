import { readFileSync } from 'node:fs';
import { describe, expect, it } from 'vitest';

interface AngularJson {
  projects: {
    'web-shell': {
      architect: {
        esbuild: {
          options: {
            polyfills?: string[];
          };
        };
      };
    };
  };
}

describe('web-shell Angular config', () => {
  it('loads the es-module-shims polyfill for Native Federation shim mode', () => {
    const configPath = new URL('../../../../apps/web-shell/angular.json', import.meta.url);
    const config = JSON.parse(readFileSync(configPath, 'utf8')) as AngularJson;

    expect(config.projects['web-shell'].architect.esbuild.options.polyfills).toContain(
      'es-module-shims',
    );
  });
});
