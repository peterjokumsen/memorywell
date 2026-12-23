import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { afterEach, describe, expect, it } from 'vitest';
import {
  GO_BINARY_RELATIVE_PATH,
  MINIMUM_BICEP_VERSION,
  WORKSPACE_BICEP_VERSION,
  checkBicepVersion,
  compareVersions,
  executeBicepTask,
  parseBicepVersion,
  type BicepExecutorContext,
  type BicepExecutorDeps,
  type CommandResult,
} from './runtime.js';

const tempDirs: string[] = [];

function makeWorkspace(): string {
  const dir = mkdtempSync(join(tmpdir(), 'nx-bicep-runtime-'));
  tempDirs.push(dir);
  return dir;
}

function writeFile(root: string, relativePath: string, content: string): void {
  const absolute = join(root, relativePath);
  mkdirSync(join(absolute, '..'), { recursive: true });
  writeFileSync(absolute, content);
}

function createWorkspaceFixture(): { root: string; context: BicepExecutorContext } {
  const root = makeWorkspace();
  writeFile(root, 'infra/bicep.project.json', '{"name":"infra"}');
  writeFile(root, 'infra/main.bicep', "targetScope = 'subscription'\n");
  writeFile(root, 'infra/modules/storage.bicep', '');
  writeFile(root, 'infra/shared.bicepparam', "using './main.bicep'\n");
  writeFile(root, 'infra/modules/workbook.json', '{}');
  const context: BicepExecutorContext = {
    root,
    projectName: 'infra',
    projectsConfigurations: { projects: { infra: { root: 'infra' } } },
  };
  return { root, context };
}

function versionResult(version = WORKSPACE_BICEP_VERSION): CommandResult {
  return {
    code: 0,
    stdout: `Bicep CLI version ${version} (abcdef)\n`,
    stderr: '',
  };
}

function recordingDeps(handler?: (command: string, args: string[]) => CommandResult): {
  deps: Partial<BicepExecutorDeps>;
  calls: Array<{ command: string; args: string[]; env?: Record<string, string | undefined> }>;
  logs: string[];
  warnings: string[];
  errors: string[];
  removed: string[];
} {
  const calls: Array<{
    command: string;
    args: string[];
    env?: Record<string, string | undefined>;
  }> = [];
  const logs: string[] = [];
  const warnings: string[] = [];
  const errors: string[] = [];
  const removed: string[] = [];
  const deps: Partial<BicepExecutorDeps> = {
    runCommand: async (command, args, options) => {
      calls.push({ command, args, env: options?.env });
      if (handler) {
        return handler(command, args);
      }
      if (command === 'bicep') {
        return versionResult();
      }
      return { code: 0, stdout: '', stderr: '' };
    },
    fileExists: () => true,
    makeTempDir: () => '/tmp/nx-bicep-test-output',
    removeDir: (path) => removed.push(path),
    log: (message) => logs.push(message),
    warn: (message) => warnings.push(message),
    error: (message) => errors.push(message),
  };
  return { deps, calls, logs, warnings, errors, removed };
}

afterEach(() => {
  while (tempDirs.length > 0) {
    rmSync(tempDirs.pop()!, { recursive: true, force: true });
  }
});

describe('Bicep version parsing', () => {
  it('parses version output and compares semver values', () => {
    expect(parseBicepVersion('Bicep CLI version 0.48.1 (cec7951cf6)')).toBe('0.48.1');
    expect(parseBicepVersion('Bicep CLI version 0.49.0')).toBe('0.49.0');
    expect(parseBicepVersion('no version here')).toBeNull();
    expect(compareVersions('0.48.1', '0.48.1')).toBe(0);
    expect(compareVersions('0.48.2', '0.48.1')).toBeGreaterThan(0);
    expect(compareVersions('0.47.9', '0.48.1')).toBeLessThan(0);
    expect(compareVersions('1.0.0', '0.48.1')).toBeGreaterThan(0);
  });

  it('accepts the pinned version, warns on newer, rejects older or unparseable', () => {
    expect(checkBicepVersion(`Bicep CLI version ${WORKSPACE_BICEP_VERSION}`)).toEqual({
      ok: true,
      version: WORKSPACE_BICEP_VERSION,
    });
    const newer = checkBicepVersion('Bicep CLI version 0.49.0');
    expect(newer.ok).toBe(true);
    expect(newer.version).toBe('0.49.0');
    expect(newer.warning).toContain('newer than the workspace toolchain pin');
    const older = checkBicepVersion('Bicep CLI version 0.47.0');
    expect(older.ok).toBe(false);
    expect(older.error).toContain(`older than the required minimum ${MINIMUM_BICEP_VERSION}`);
    const unparseable = checkBicepVersion('unexpected');
    expect(unparseable.ok).toBe(false);
    expect(unparseable.error).toContain('Unable to determine the Bicep CLI version');
  });
});

describe('executeBicepTask', () => {
  it('runs a scoped Go build in an isolated temporary output directory', async () => {
    const { root, context } = createWorkspaceFixture();
    const { deps, calls, removed } = recordingDeps();
    const result = await executeBicepTask('build', context, deps);
    expect(result).toEqual({ success: true });
    expect(calls).toHaveLength(2);
    expect(calls[0]).toMatchObject({ command: 'bicep', args: ['--version'] });
    expect(calls[1].command).toBe(join(root, GO_BINARY_RELATIVE_PATH));
    expect(calls[1].args).toEqual([
      'validate',
      'bicep',
      '--root',
      'infra',
      '--operation',
      'build',
      '--files',
      'infra/main.bicep,infra/modules/storage.bicep,infra/shared.bicepparam',
      '--outdir',
      '/tmp/nx-bicep-test-output',
    ]);
    expect(calls[1].env?.BICEP_MODE).toBe('bicep');
    expect(removed).toEqual(['/tmp/nx-bicep-test-output']);
  });

  it.each(['lint', 'format-check', 'format'] as const)(
    'does not allocate compile output for %s',
    async (operation) => {
      const { context } = createWorkspaceFixture();
      const { deps, calls, removed } = recordingDeps();
      const result = await executeBicepTask(operation, context, deps);
      expect(result).toEqual({ success: true });
      expect(calls[1].args).toContain(operation);
      expect(calls[1].args).not.toContain('--outdir');
      expect(removed).toEqual([]);
    },
  );

  it('warns but proceeds when a newer Bicep CLI is installed', async () => {
    const { context } = createWorkspaceFixture();
    const { deps, warnings } = recordingDeps((command) => {
      if (command === 'bicep') {
        return versionResult('0.49.0');
      }
      return { code: 0, stdout: '', stderr: '' };
    });
    await expect(executeBicepTask('lint', context, deps)).resolves.toEqual({ success: true });
    expect(warnings[0]).toContain('newer than the workspace toolchain pin');
  });

  it('fails fast for missing, unparseable, or older Bicep CLI before invoking Go', async () => {
    const scenarios: Array<{ handler: () => CommandResult; needle: string }> = [
      {
        handler: () => ({
          code: null,
          stdout: '',
          stderr: '',
          error: new Error('spawn bicep ENOENT'),
        }),
        needle: 'Bicep CLI is required',
      },
      { handler: () => versionResult('0.47.0'), needle: 'older than the required minimum' },
      {
        handler: () => ({ code: 0, stdout: 'garbage', stderr: '' }),
        needle: 'Unable to determine',
      },
    ];
    for (const scenario of scenarios) {
      const { context } = createWorkspaceFixture();
      const { deps, calls, errors } = recordingDeps((command) =>
        command === 'bicep' ? scenario.handler() : { code: 0, stdout: '', stderr: '' },
      );
      await expect(executeBicepTask('build', context, deps)).resolves.toEqual({ success: false });
      expect(calls.filter((call) => call.command !== 'bicep')).toHaveLength(0);
      expect(errors.join('\n')).toContain(scenario.needle);
    }
  });

  it('fails clearly when the Go validator binary is missing', async () => {
    const { context } = createWorkspaceFixture();
    const { deps, errors } = recordingDeps();
    deps.fileExists = () => false;
    await expect(executeBicepTask('build', context, deps)).resolves.toEqual({ success: false });
    expect(errors.join('\n')).toContain('memwell-cli binary not found');
  });

  it('cleans up temporary output and fails when the Go validator fails', async () => {
    const { context } = createWorkspaceFixture();
    const { deps, removed, errors, logs } = recordingDeps((command) => {
      if (command === 'bicep') {
        return versionResult();
      }
      return { code: 1, stdout: 'validator output', stderr: 'validator error' };
    });
    await expect(executeBicepTask('build', context, deps)).resolves.toEqual({ success: false });
    expect(removed).toEqual(['/tmp/nx-bicep-test-output']);
    expect(logs.join('\n')).toContain('validator output');
    expect(errors.join('\n')).toContain('validator error');
    expect(errors.join('\n')).toContain('Bicep build failed with exit code 1');
  });

  it('succeeds as a no-op when a project owns no Bicep files', async () => {
    const root = makeWorkspace();
    writeFile(root, 'empty/bicep.project.json', '{"name":"empty"}');
    const context: BicepExecutorContext = {
      root,
      projectName: 'empty',
      projectsConfigurations: { projects: { empty: { root: 'empty' } } },
    };
    const { deps, calls, logs } = recordingDeps();
    await expect(executeBicepTask('build', context, deps)).resolves.toEqual({ success: true });
    expect(calls).toEqual([]);
    expect(logs.join('\n')).toContain('No Bicep files owned');
  });

  it('surfaces manifest errors and unresolvable project contexts', async () => {
    const { root } = createWorkspaceFixture();
    writeFile(root, 'broken/bicep.project.json', '{"include":["**/*.bicep"]}');
    const { deps, errors, calls } = recordingDeps();
    const brokenContext: BicepExecutorContext = {
      root,
      projectName: 'broken',
      projectsConfigurations: { projects: { broken: { root: 'broken' } } },
    };
    await expect(executeBicepTask('build', brokenContext, deps)).resolves.toEqual({
      success: false,
    });
    expect(errors.join('\n')).toContain('"name" is required');
    await expect(executeBicepTask('build', { root: makeWorkspace() }, deps)).resolves.toEqual({
      success: false,
    });
    expect(calls).toEqual([]);
  });

  it('carves nested Bicep projects out of owned files', async () => {
    const root = makeWorkspace();
    writeFile(root, 'infra/bicep.project.json', '{"name":"infra"}');
    writeFile(root, 'infra/main.bicep', '');
    writeFile(root, 'infra/modules/bicep.project.json', '{"name":"infra-modules"}');
    writeFile(root, 'infra/modules/storage.bicep', '');
    const context: BicepExecutorContext = {
      root,
      projectName: 'infra',
      projectsConfigurations: { projects: { infra: { root: 'infra' } } },
    };
    const { deps, calls } = recordingDeps();
    await expect(executeBicepTask('build', context, deps)).resolves.toEqual({ success: true });
    const filesArg = calls[1].args[calls[1].args.indexOf('--files') + 1];
    expect(filesArg).toBe('infra/main.bicep');
  });

  it('restores pinned external references before build or lint', async () => {
    const { root, context } = createWorkspaceFixture();
    writeFile(
      root,
      'infra/main.bicep',
      "module registry 'br:registry.example.com/team/mod:1.2.3' = {}\n",
    );
    const { deps, calls, warnings } = recordingDeps();
    await expect(executeBicepTask('build', context, deps)).resolves.toEqual({ success: true });
    expect(calls.map((call) => [call.command, call.args])).toEqual([
      ['bicep', ['--version']],
      ['bicep', ['restore', 'infra/main.bicep']],
      [
        join(root, GO_BINARY_RELATIVE_PATH),
        [
          'validate',
          'bicep',
          '--root',
          'infra',
          '--operation',
          'build',
          '--files',
          'infra/main.bicep,infra/modules/storage.bicep,infra/shared.bicepparam',
          '--outdir',
          '/tmp/nx-bicep-test-output',
        ],
      ],
    ]);
    expect(warnings).toEqual([]);
  });

  it('warns for mutable external references but still restores and runs', async () => {
    const { root, context } = createWorkspaceFixture();
    writeFile(
      root,
      'infra/main.bicep',
      "module mutable 'br:registry.example.com/team/mod:latest' = {}\n",
    );
    const { deps, calls, warnings } = recordingDeps();
    await expect(executeBicepTask('lint', context, deps)).resolves.toEqual({ success: true });
    expect(calls.some((call) => call.args[0] === 'restore')).toBe(true);
    expect(warnings.join('\n')).toContain('is not immutable');
  });

  it('fails clearly when external restore fails and never runs format restores', async () => {
    const { root, context } = createWorkspaceFixture();
    writeFile(
      root,
      'infra/main.bicep',
      "module registry 'br:registry.example.com/team/mod:1.2.3' = {}\n",
    );
    const { deps, calls, errors } = recordingDeps((command, args) => {
      if (command === 'bicep' && args[0] === 'restore') {
        return { code: 1, stdout: '', stderr: 'registry unavailable' };
      }
      if (command === 'bicep') {
        return versionResult();
      }
      return { code: 0, stdout: '', stderr: '' };
    });
    await expect(executeBicepTask('build', context, deps)).resolves.toEqual({ success: false });
    expect(errors.join('\n')).toContain('Failed to restore external Bicep references');
    expect(calls.filter((call) => call.command !== 'bicep')).toHaveLength(0);

    const formatCalls = recordingDeps();
    await expect(executeBicepTask('format-check', context, formatCalls.deps)).resolves.toEqual({
      success: true,
    });
    expect(formatCalls.calls.some((call) => call.args[0] === 'restore')).toBe(false);
  });

  it('fails on unresolved local references before invoking Go or Bicep build', async () => {
    const { root, context } = createWorkspaceFixture();
    writeFile(root, 'infra/main.bicep', "module missing './missing.bicep' = {}\n");
    const { deps, calls, errors } = recordingDeps();
    await expect(executeBicepTask('build', context, deps)).resolves.toEqual({ success: false });
    expect(calls).toEqual([]);
    expect(errors.join('\n')).toContain('unresolved local module reference');
  });

  it('runs real Bicep version check output shape when available', () => {
    expect(checkBicepVersion(versionResult().stdout).ok).toBe(true);
  });
});
