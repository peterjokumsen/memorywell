import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const { runDotnetCommand } = vi.hoisted(() => ({
  runDotnetCommand: vi.fn(),
}));

vi.mock('../../helpers/dotnet-command.js', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../../helpers/dotnet-command.js')>();
  return { ...actual, runDotnetCommand };
});

import formatExecutor from './executor.js';

const tempDirs: string[] = [];

function makeWorkspace() {
  const root = mkdtempSync(join(tmpdir(), 'api-plugin-format-executor-'));
  tempDirs.push(root);
  mkdirSync(join(root, 'app', 'tests'), { recursive: true });
  writeFileSync(join(root, 'app', 'App.csproj'), '<Project />\n');
  writeFileSync(join(root, 'app', 'Program.cs'), 'class Program {}\n');
  writeFileSync(join(root, 'app', 'tests', 'Tests.csproj'), '<Project />\n');
  writeFileSync(join(root, 'Directory.Build.props'), '<Project />\n');
  writeFileSync(join(root, 'MemoryWell.slnx'), '<Solution />\n');
  const context = {
    root,
    projectName: 'app',
    projectsConfigurations: {
      projects: {
        app: { root: 'app' },
        tests: { root: 'app/tests' },
      },
    },
  };
  return { root, context };
}

beforeEach(() => {
  runDotnetCommand.mockReset();
  runDotnetCommand.mockResolvedValue({ success: true });
});

afterEach(() => {
  while (tempDirs.length > 0) {
    rmSync(tempDirs.pop(), { recursive: true, force: true });
  }
});

describe('format executor', () => {
  it('runs CSharpier check only over project-owned files from the workspace root', async () => {
    const { root, context } = makeWorkspace();

    await expect(formatExecutor({ check: true }, context)).resolves.toEqual({ success: true });

    expect(runDotnetCommand).toHaveBeenCalledWith(
      'tool',
      ['run', 'csharpier', '--', 'check', 'app/App.csproj', 'app/Program.cs'],
      root,
    );
  });

  it('runs CSharpier format by default without mutating check mode', async () => {
    const { root, context } = makeWorkspace();

    await expect(formatExecutor(undefined, context)).resolves.toEqual({ success: true });

    expect(runDotnetCommand).toHaveBeenCalledWith(
      'tool',
      ['run', 'csharpier', '--', 'format', 'app/App.csproj', 'app/Program.cs'],
      root,
    );
  });

  it('supports explicit root .NET XML files', async () => {
    const { root, context } = makeWorkspace();

    await expect(
      formatExecutor({ check: true, files: ['MemoryWell.slnx', 'Directory.Build.props'] }, context),
    ).resolves.toEqual({ success: true });

    expect(runDotnetCommand).toHaveBeenCalledWith(
      'tool',
      ['run', 'csharpier', '--', 'check', 'Directory.Build.props', 'MemoryWell.slnx'],
      root,
    );
  });

  it('fails cleanly without spawning dotnet for invalid scopes or missing project roots', async () => {
    const { root, context } = makeWorkspace();
    const errorSpy = vi.spyOn(console, 'error').mockImplementation(() => undefined);

    await expect(formatExecutor({ files: ['Missing.cs'] }, context)).resolves.toEqual({
      success: false,
    });
    await expect(formatExecutor({}, { ...context, projectName: 'missing' })).resolves.toEqual({
      success: false,
    });
    await expect(formatExecutor({}, { root })).resolves.toEqual({ success: false });

    expect(runDotnetCommand).not.toHaveBeenCalled();
    errorSpy.mockRestore();
  });

  it('returns failure when the local tool is missing or reports unformatted files', async () => {
    const { context } = makeWorkspace();
    runDotnetCommand.mockResolvedValue({ success: false });
    const errorSpy = vi.spyOn(console, 'error').mockImplementation(() => undefined);

    await expect(formatExecutor({ check: true }, context)).resolves.toEqual({ success: false });

    expect(errorSpy).toHaveBeenCalledWith(expect.stringContaining('dotnet tool restore'));
    errorSpy.mockRestore();
  });

  it('is a successful no-op when a project owns no supported files', async () => {
    const root = mkdtempSync(join(tmpdir(), 'api-plugin-format-empty-'));
    tempDirs.push(root);
    mkdirSync(join(root, 'empty'));
    writeFileSync(join(root, 'empty', 'README.md'), '# Empty\n');
    const logSpy = vi.spyOn(console, 'log').mockImplementation(() => undefined);

    await expect(
      formatExecutor(
        {},
        {
          root,
          projectName: 'empty',
          projectsConfigurations: { projects: { empty: { root: 'empty' } } },
        },
      ),
    ).resolves.toEqual({ success: true });

    expect(runDotnetCommand).not.toHaveBeenCalled();
    logSpy.mockRestore();
  });
});
