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

function writeValidator(root: string, output: string[]) {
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
      `print(json.dumps(${JSON.stringify(output)}))`,
      `sys.exit(${output.length > 0 ? 1 : 0})`,
    ].join('\n'),
  );
}

afterEach(() => {
  while (tempDirs.length > 0) {
    rmSync(tempDirs.pop()!, { recursive: true, force: true });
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
  it('fails closed when the Python route validator is missing', () => {
    const root = makeTempDir();
    expect(findApiRouteViolations(root)).toEqual([
      'backends/bff/memorywell_bff/routes.py: missing fail-closed Python route validator',
    ]);
  });

  it('returns no violations when the Python validator passes', () => {
    const root = makeTempDir();
    writeValidator(root, []);
    expect(findApiRouteViolations(root)).toEqual([]);
  });

  it('returns validator diagnostics and fails closed on violations', () => {
    const root = makeTempDir();
    writeValidator(root, ['route violation from Python validator']);
    expect(findApiRouteViolations(root)).toEqual(['route violation from Python validator']);
  });

  it('fails closed when the validator cannot produce valid JSON', () => {
    const root = makeTempDir();
    mkdirSync(join(root, 'backends/bff/memorywell_bff'), { recursive: true });
    writeFileSync(join(root, 'backends/bff/memorywell_bff/__init__.py'), '');
    writeFileSync(
      join(root, 'backends/bff/memorywell_bff/routes.py'),
      'import sys\nprint("not-json")\nsys.exit(0)\n',
    );
    expect(findApiRouteViolations(root)[0]).toContain('Python BFF route validator failed');
  });
});
