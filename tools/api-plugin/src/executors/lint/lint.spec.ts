import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { afterEach, describe, expect, it, vi } from 'vitest';
import lintExecutor from './executor.js';

const tempDirs: string[] = [];

function makeWorkspace(route: string) {
  const root = mkdtempSync(join(tmpdir(), 'api-plugin-lint-'));
  tempDirs.push(root);
  mkdirSync(join(root, 'backends/bff/Functions'), { recursive: true });
  writeFileSync(join(root, 'backends/bff/Functions/BffFunctions.cs'), `Route = "${route}"\n`);
  return {
    root,
    context: {
      root,
      projectName: 'backends-bff',
      projectsConfigurations: { projects: { 'backends-bff': { root: 'backends/bff' } } },
    },
  };
}

afterEach(() => {
  while (tempDirs.length > 0) {
    rmSync(tempDirs.pop(), { recursive: true, force: true });
  }
});

describe('lint executor', () => {
  it('validates API routes without invoking legacy dotnet format', async () => {
    const { context } = makeWorkspace('review/alias/{flagId}/apply');

    await expect(lintExecutor({}, context)).resolves.toEqual({ success: true });
  });

  it('still fails on non-REST route violations', async () => {
    const { context } = makeWorkspace('aliasHistory');
    const errorSpy = vi.spyOn(console, 'error').mockImplementation(() => undefined);

    await expect(lintExecutor({}, context)).resolves.toEqual({ success: false });

    expect(errorSpy).toHaveBeenCalledWith(
      expect.stringContaining('Non-REST/kebab-case API route(s) detected'),
    );
    errorSpy.mockRestore();
  });

  it('fails when the project root cannot be resolved', async () => {
    const { root } = makeWorkspace('households');
    const errorSpy = vi.spyOn(console, 'error').mockImplementation(() => undefined);

    await expect(lintExecutor({}, { root, projectName: 'missing' })).resolves.toEqual({
      success: false,
    });

    expect(errorSpy).toHaveBeenCalledWith(
      expect.stringContaining('Could not resolve the project root'),
    );
    errorSpy.mockRestore();
  });
});
