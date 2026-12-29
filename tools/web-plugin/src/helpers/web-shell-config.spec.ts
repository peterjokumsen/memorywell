import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';

const workspaceRoot = fileURLToPath(new URL('../../../../', import.meta.url));

function readWorkspaceFile(relativePath: string): string {
  return readFileSync(`${workspaceRoot}${relativePath}`, 'utf8');
}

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

  it('keeps Angular Material and UI barrel dependencies off the public landing path', () => {
    const app = readWorkspaceFile('apps/web-shell/src/app/app.ts');
    const landing = readWorkspaceFile('apps/web-shell/src/app/landing/landing-page.component.ts');
    const routes = readWorkspaceFile('apps/web-shell/src/app/app.routes.ts');
    const remoteLoader = readWorkspaceFile('apps/web-shell/src/app/remote-route-loader.ts');

    expect(app).not.toContain('@angular/material');
    expect(landing).not.toContain('@angular/material');
    expect(app).not.toContain('@memorywell/web-lib-ui');
    expect(landing).not.toContain('@memorywell/web-lib-ui');
    expect(app).toContain('@defer (on immediate)');
    expect(app).toContain('@defer (when chronicles().length > 1)');
    expect(app.match(/@error\s*\{/g)?.length).toBeGreaterThanOrEqual(2);
    expect(app).toContain('<mw-shell-reload-fallback');
    expect(routes).not.toContain('LockedRecipientComponent } from');
    expect(routes).toContain("import('./locked-recipient/locked-recipient.component')");
    expect(remoteLoader).not.toContain('import { RemoteUnavailableComponent }');
    expect(remoteLoader).toContain("import('./remote-unavailable.component')");
  });
});
