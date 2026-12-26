import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { afterEach, describe, expect, it } from 'vitest';
import { findApiRouteViolations, isKebabCaseRoute } from './api-routes.js';

const tempDirs: string[] = [];

function makeTempDir() {
  const dir = mkdtempSync(join(tmpdir(), 'api-plugin-'));
  tempDirs.push(dir);
  return dir;
}

afterEach(() => {
  while (tempDirs.length > 0) {
    rmSync(tempDirs.pop(), { recursive: true, force: true });
  }
});

describe('isKebabCaseRoute', () => {
  it('accepts lowercase kebab-case', () => {
    expect(isKebabCaseRoute('alias-history')).toBe(true);
    expect(isKebabCaseRoute('households')).toBe(true);
  });

  it('rejects camelCase, uppercase, and underscores', () => {
    expect(isKebabCaseRoute('aliasHistory')).toBe(false);
    expect(isKebabCaseRoute('AliasHistory')).toBe(false);
    expect(isKebabCaseRoute('alias_history')).toBe(false);
  });
});

describe('findApiRouteViolations', () => {
  it('returns no violations for a clean workspace', () => {
    const root = makeTempDir();
    mkdirSync(join(root, 'backends/bff/Functions'), { recursive: true });
    mkdirSync(join(root, 'libs/ts-lib-api-client/src'), { recursive: true });

    writeFileSync(
      join(root, 'backends/bff/Functions/BffFunctions.cs'),
      'Route = "alias-history"\nRoute = "households/{id}"\n',
    );
    writeFileSync(
      join(root, 'libs/ts-lib-api-client/src/bff-client.ts'),
      "export const BFF_ENTITIES = [\n  'households',\n  'alias-history',\n] as const;\n",
    );

    expect(findApiRouteViolations(root)).toEqual([]);
  });

  it('validates multiple BFF route files in deterministic sorted order', () => {
    const root = makeTempDir();
    mkdirSync(join(root, 'backends/bff/Functions'), { recursive: true });
    writeFileSync(
      join(root, 'backends/bff/Functions/ZetaFunctions.cs'),
      'Route = "timeline/{id}"\n',
    );
    writeFileSync(
      join(root, 'backends/bff/Functions/AlphaFunctions.cs'),
      'Route = "alias-history"\n',
    );

    expect(findApiRouteViolations(root)).toEqual([]);
  });

  it('reports camelCase route violations', () => {
    const root = makeTempDir();
    mkdirSync(join(root, 'backends/bff/Functions'), { recursive: true });
    writeFileSync(join(root, 'backends/bff/Functions/BffFunctions.cs'), 'Route = "aliasHistory"\n');

    expect(findApiRouteViolations(root)).toContain(
      'backends/bff/Functions/BffFunctions.cs: Route "aliasHistory" is not kebab-case',
    );
  });

  it('accepts nested kebab-case routes with parameters', () => {
    const root = makeTempDir();
    mkdirSync(join(root, 'backends/bff/Functions'), { recursive: true });
    writeFileSync(
      join(root, 'backends/bff/Functions/BffFunctions.cs'),
      'Route = "review/alias/{flagId}/apply"\n',
    );

    expect(findApiRouteViolations(root)).toEqual([]);
  });

  it('rejects nested routes containing a non-kebab-case segment', () => {
    const root = makeTempDir();
    mkdirSync(join(root, 'backends/bff/Functions'), { recursive: true });
    writeFileSync(
      join(root, 'backends/bff/Functions/BffFunctions.cs'),
      'Route = "review/alias/{flagId}/applyAlias"\n',
    );

    expect(findApiRouteViolations(root)).toContain(
      'backends/bff/Functions/BffFunctions.cs: Route "review/alias/{flagId}/applyAlias" is not kebab-case',
    );
  });

  it('fails closed when route sources are missing entirely', () => {
    const root = makeTempDir();
    expect(findApiRouteViolations(root)).toContain(
      'backends/bff/Functions: route source directory is missing',
    );
  });

  it('delegates to the Python route validator when present', () => {
    const root = makeTempDir();
    mkdirSync(join(root, 'backends/bff/memorywell_bff'), { recursive: true });
    writeFileSync(join(root, 'backends/bff/memorywell_bff/__init__.py'), '');
    writeFileSync(
      join(root, 'backends/bff/memorywell_bff/routes.py'),
      [
        'import argparse, json, sys',
        'parser = argparse.ArgumentParser()',
        'parser.add_argument("--root")',
        'parser.add_argument("--json", action="store_true")',
        'parser.parse_args()',
        'print(json.dumps(["fake violation"]))',
        'sys.exit(1)',
      ].join('\n'),
    );
    expect(findApiRouteViolations(root)).toEqual(['fake violation']);
  });
});
