import { mkdirSync, mkdtempSync, rmSync, symlinkSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { afterEach, describe, expect, it } from 'vitest';
import { findBrokenSymlinks, formatBrokenSymlinksMessage } from './broken-symlinks.js';

const tempDirs: string[] = [];

function makeTempDir() {
  const dir = mkdtempSync(join(tmpdir(), 'web-plugin-'));
  tempDirs.push(dir);
  return dir;
}

afterEach(() => {
  while (tempDirs.length > 0) {
    rmSync(tempDirs.pop(), { recursive: true, force: true });
  }
});

describe('findBrokenSymlinks', () => {
  it('returns no paths when the directory does not exist', () => {
    const root = makeTempDir();

    expect(findBrokenSymlinks(join(root, 'missing'))).toEqual([]);
  });

  it('returns broken symlinks and ignores valid links and files', () => {
    const apps = join(makeTempDir(), 'apps');
    const realFile = join(apps, 'web-shell', 'src', 'main.ts');
    mkdirSync(join(apps, 'web-shell', 'src'), { recursive: true });
    writeFileSync(realFile, 'export {};\n');
    symlinkSync(realFile, join(apps, 'web-shell', 'src', 'valid-link.ts'));

    const broken = join(apps, 'web', 'node_modules', '@testing-library', 'jest-dom');
    mkdirSync(join(apps, 'web', 'node_modules', '@testing-library'), { recursive: true });
    symlinkSync('/nonexistent/store/pkg', broken);

    expect(findBrokenSymlinks(apps)).toEqual([broken]);
  });

  it('ignores valid directory symlinks without traversing them', () => {
    const root = makeTempDir();
    const apps = join(root, 'apps');
    const target = join(root, 'outside');
    mkdirSync(apps, { recursive: true });
    mkdirSync(target, { recursive: true });
    symlinkSync('/nonexistent/store/pkg', join(target, 'broken'));
    symlinkSync(target, join(apps, 'linked-dir'));

    expect(findBrokenSymlinks(apps)).toEqual([]);
  });
});

describe('formatBrokenSymlinksMessage', () => {
  it('lists relative paths, targets, and remediation', () => {
    const root = makeTempDir();
    const broken = join(root, 'apps', 'web', 'node_modules', '@testing-library', 'jest-dom');
    mkdirSync(join(root, 'apps', 'web', 'node_modules', '@testing-library'), { recursive: true });
    symlinkSync('/nonexistent/store/pkg', broken);

    const message = formatBrokenSymlinksMessage([broken], root);

    expect(message).toContain(
      '  - apps/web/node_modules/@testing-library/jest-dom -> /nonexistent/store/pkg',
    );
    expect(message).toContain('move any files you still need (for example .env) out');
    expect(message).toContain('pnpm install');
  });
});
