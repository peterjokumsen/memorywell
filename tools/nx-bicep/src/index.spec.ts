import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { afterEach, describe, expect, it } from 'vitest';
import { createNodes, name } from './index.js';

const workspaceRoot = fileURLToPath(new URL('../../../', import.meta.url));
const tempDirs: string[] = [];

function makeTempDir(): string {
  const dir = mkdtempSync(join(tmpdir(), 'nx-bicep-index-'));
  tempDirs.push(dir);
  return dir;
}

function writeFile(root: string, relativePath: string, content: string): void {
  const absolutePath = join(root, relativePath);
  mkdirSync(join(absolutePath, '..'), { recursive: true });
  writeFileSync(absolutePath, content);
}

afterEach(() => {
  while (tempDirs.length > 0) {
    rmSync(tempDirs.pop()!, { recursive: true, force: true });
  }
});

const createNodesFunction = createNodes[1] as (
  files: readonly string[],
  options: { exclude?: string[] } | undefined,
  context: { workspaceRoot: string; nxJsonConfiguration: unknown },
) => Array<readonly [string, { projects: Record<string, Record<string, unknown>> }]>;

describe('nx-bicep createNodes', () => {
  it('names and matches the bicep project manifest pattern', () => {
    expect(name).toBe('@memorywell/nx-bicep');
    expect(createNodes[0]).toBe('**/bicep.project.json');
  });

  it('discovers the workspace infra project without runtime Bicep calls', async () => {
    const results = await createNodesFunction(['infra/bicep.project.json'], undefined, {
      workspaceRoot,
      nxJsonConfiguration: {},
    });
    expect(results).toHaveLength(1);
    expect(results[0][0]).toBe('infra/bicep.project.json');
    const project = results[0][1].projects.infra;
    expect(project).toMatchObject({
      name: 'infra',
      root: 'infra',
      projectType: 'library',
      tags: ['platform:bicep', 'scope:infra'],
    });
    const targets = project.targets as Record<string, Record<string, unknown>>;
    expect(targets.build).toMatchObject({
      executor: '@memorywell/nx-bicep:build',
      cache: true,
    });
    expect(targets.lint).toMatchObject({ executor: '@memorywell/nx-bicep:lint', cache: true });
    expect(targets['format:check']).toMatchObject({
      executor: '@memorywell/nx-bicep:format-check',
      cache: true,
    });
    expect(targets.format).toMatchObject({
      executor: '@memorywell/nx-bicep:format',
      cache: false,
    });
    expect(targets.build.dependsOn).toContainEqual({ projects: ['memwell-cli'], target: 'build' });
  });

  it('supports excluding manifests through plugin options', async () => {
    const root = makeTempDir();
    writeFile(root, 'infra/bicep.project.json', '{"name":"infra"}');
    writeFile(root, 'other/bicep.project.json', '{"name":"other"}');
    const results = await createNodesFunction(
      ['infra/bicep.project.json', 'other/bicep.project.json'],
      { exclude: ['other/bicep.project.json'] },
      { workspaceRoot: root, nxJsonConfiguration: {} },
    );
    expect(results.map(([file]) => file)).toEqual(['infra/bicep.project.json']);
  });

  it('fails graph construction with actionable diagnostics for invalid manifests', async () => {
    const root = makeTempDir();
    writeFile(root, 'bad/bicep.project.json', '{"tags":["scope:infra"]}');
    expect(() =>
      createNodesFunction(['bad/bicep.project.json'], undefined, {
        workspaceRoot: root,
        nxJsonConfiguration: {},
      }),
    ).toThrow('nx-bicep project discovery failed');
  });

  it('returns no nodes when there are no manifests', async () => {
    const root = makeTempDir();
    expect(
      createNodesFunction([], undefined, { workspaceRoot: root, nxJsonConfiguration: {} }),
    ).toEqual([]);
  });
});
