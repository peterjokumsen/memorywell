import { mkdirSync, mkdtempSync, rmSync, symlinkSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { checkWorkspaceAppSymlinks, resolveProjectRoot, runWebCommand } from './web-executor.js';

const tempDirs: string[] = [];

function makeTempDir() {
  const dir = mkdtempSync(join(tmpdir(), 'web-plugin-'));
  tempDirs.push(dir);
  return dir;
}

afterEach(() => {
  vi.restoreAllMocks();
  while (tempDirs.length > 0) {
    rmSync(tempDirs.pop(), { recursive: true, force: true });
  }
});

describe('resolveProjectRoot', () => {
  it('resolves the project root from the Nx context', () => {
    const context = {
      root: '/workspace',
      projectName: 'web-shell',
      projectsConfigurations: {
        projects: {
          'web-shell': { root: 'apps/web-shell' },
        },
      },
    };

    expect(resolveProjectRoot(context)).toBe(join('/workspace', 'apps/web-shell'));
  });

  it('returns null when the project cannot be resolved', () => {
    expect(
      resolveProjectRoot({ root: '/workspace', projectsConfigurations: { projects: {} } }),
    ).toBeNull();
  });
});

describe('checkWorkspaceAppSymlinks', () => {
  it('succeeds when apps has no broken symlinks', () => {
    const root = makeTempDir();
    mkdirSync(join(root, 'apps'));

    expect(checkWorkspaceAppSymlinks(root)).toBe(true);
  });

  it('reports broken symlinks and returns false', () => {
    const root = makeTempDir();
    const broken = join(root, 'apps', 'web', 'node_modules', 'pkg');
    mkdirSync(join(root, 'apps', 'web', 'node_modules'), { recursive: true });
    symlinkSync('/nonexistent/store/pkg', broken);
    const errorSpy = vi.spyOn(console, 'error').mockImplementation(() => undefined);

    expect(checkWorkspaceAppSymlinks(root)).toBe(false);
    expect(errorSpy).toHaveBeenCalledWith(expect.stringContaining('apps/web/node_modules/pkg'));
  });
});

describe('runWebCommand', () => {
  it('fails before spawning Angular when apps has a broken symlink', async () => {
    const root = makeTempDir();
    mkdirSync(join(root, 'apps', 'web-shell'), { recursive: true });
    mkdirSync(join(root, 'apps', 'web', 'node_modules'), { recursive: true });
    symlinkSync('/nonexistent/store/pkg', join(root, 'apps', 'web', 'node_modules', 'pkg'));
    const errorSpy = vi.spyOn(console, 'error').mockImplementation(() => undefined);
    const context = {
      root,
      projectName: 'web-shell',
      projectsConfigurations: {
        projects: { 'web-shell': { root: 'apps/web-shell' } },
      },
    };

    const result = await runWebCommand('build', {}, context);

    expect(result).toEqual({ success: false });
    expect(errorSpy).toHaveBeenCalledWith(expect.stringContaining('Broken symlink(s) detected'));
  });

  it('fails when the project root is unknown', async () => {
    const errorSpy = vi.spyOn(console, 'error').mockImplementation(() => undefined);

    const result = await runWebCommand('serve', {}, { root: '/workspace' });

    expect(result).toEqual({ success: false });
    expect(errorSpy).toHaveBeenCalledWith(
      expect.stringContaining('Could not resolve the project root'),
    );
  });
});
