import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { afterEach, describe, expect, it } from 'vitest';
import { buildCSharpierArgs, resolveCSharpierMode, resolveFormatFiles } from './csharpier.js';

const tempDirs: string[] = [];

function makeWorkspace() {
  const root = mkdtempSync(join(tmpdir(), 'api-plugin-csharpier-'));
  tempDirs.push(root);
  mkdirSync(join(root, 'app', 'tests'), { recursive: true });
  mkdirSync(join(root, 'app', 'obj'), { recursive: true });
  mkdirSync(join(root, 'app', 'bin'), { recursive: true });
  writeFileSync(join(root, 'app', 'Program.cs'), 'class Program {}\n');
  writeFileSync(join(root, 'app', 'App.csproj'), '<Project />\n');
  writeFileSync(join(root, 'app', 'README.md'), '# App\n');
  writeFileSync(join(root, 'app', 'tests', 'Tests.csproj'), '<Project />\n');
  writeFileSync(join(root, 'app', 'tests', 'Tests.cs'), 'class Tests {}\n');
  writeFileSync(join(root, 'app', 'obj', 'Generated.cs'), 'class Generated {}\n');
  writeFileSync(join(root, 'app', 'bin', 'Output.cs'), 'class Output {}\n');
  writeFileSync(join(root, 'Directory.Build.props'), '<Project />\n');
  writeFileSync(join(root, 'MemoryWell.slnx'), '<Solution />\n');
  const context = {
    root,
    projectsConfigurations: {
      projects: {
        app: { root: 'app' },
        tests: { root: 'app/tests' },
      },
    },
  };
  return { root, context };
}

afterEach(() => {
  while (tempDirs.length > 0) {
    rmSync(tempDirs.pop(), { recursive: true, force: true });
  }
});

describe('resolveFormatFiles', () => {
  it('collects project-owned source and project XML without nested projects or build output', () => {
    const { root, context } = makeWorkspace();

    expect(resolveFormatFiles(context, join(root, 'app'))).toEqual([
      'app/App.csproj',
      'app/Program.cs',
    ]);
  });

  it('resolves explicit workspace-relative files for shared root .NET XML', () => {
    const { root, context } = makeWorkspace();

    expect(
      resolveFormatFiles(context, join(root, 'backends/workspace'), [
        'MemoryWell.slnx',
        'Directory.Build.props',
      ]),
    ).toEqual(['Directory.Build.props', 'MemoryWell.slnx']);
  });

  it('rejects missing, escaping, and empty explicit file lists', () => {
    const { root, context } = makeWorkspace();

    expect(() =>
      resolveFormatFiles(context, join(root, 'app'), ['Directory.Build.props', 'Missing.cs']),
    ).toThrow(/does not exist/);
    expect(() => resolveFormatFiles(context, join(root, 'app'), ['../outside.cs'])).toThrow(
      /escapes the workspace root/,
    );
    expect(() => resolveFormatFiles(context, join(root, 'app'), [])).toThrow(/at least one path/);
  });
});

describe('buildCSharpierArgs', () => {
  it('builds local-tool check and format invocations without restore or build', () => {
    expect(buildCSharpierArgs('check', ['app/App.csproj', 'app/Program.cs'])).toEqual([
      'run',
      'csharpier',
      '--',
      'check',
      'app/App.csproj',
      'app/Program.cs',
    ]);
    expect(buildCSharpierArgs('format', ['app/Program.cs'])).toEqual([
      'run',
      'csharpier',
      '--',
      'format',
      'app/Program.cs',
    ]);
  });
});

describe('resolveCSharpierMode', () => {
  it('defaults to format and selects check only when explicitly requested', () => {
    expect(resolveCSharpierMode(undefined)).toBe('format');
    expect(resolveCSharpierMode({})).toBe('format');
    expect(resolveCSharpierMode({ check: false })).toBe('format');
    expect(resolveCSharpierMode({ check: true })).toBe('check');
  });
});
