import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { analyzeProjectReferences, classifyExternalReference } from './analysis.js';
import { createDependencies } from './dependencies.js';
import { bicepConfigInputPatterns, createNodes, discoverBicepProjectDescriptors } from './index.js';

const DIGEST = 'a'.repeat(64);
const tempDirs: string[] = [];

function makeWorkspace(): string {
  const dir = mkdtempSync(join(tmpdir(), 'nx-bicep-analysis-'));
  tempDirs.push(dir);
  return dir;
}

function writeFile(root: string, relativePath: string, content: string): void {
  const absolute = join(root, relativePath);
  mkdirSync(join(absolute, '..'), { recursive: true });
  writeFileSync(absolute, content);
}

function nestedWorkspace(): string {
  const root = makeWorkspace();
  writeFile(root, 'infra/bicep.project.json', '{"name":"infra"}');
  writeFile(
    root,
    'infra/main.bicep',
    "import { Global } from './_types.bicep'\nmodule storage './modules/storage.bicep' = {}\n",
  );
  writeFile(root, 'infra/_types.bicep', 'type Global = { name: string }\n');
  writeFile(root, 'infra/modules/bicep.project.json', '{"name":"infra-modules"}');
  writeFile(root, 'infra/modules/storage.bicep', "import { Global } from '../_types.bicep'\n");
  return root;
}

afterEach(() => {
  vi.restoreAllMocks();
  while (tempDirs.length > 0) {
    rmSync(tempDirs.pop()!, { recursive: true, force: true });
  }
});

describe('classifyExternalReference', () => {
  it('treats exact semver and digest br refs as immutable', () => {
    expect(classifyExternalReference('br:registry.example.com/team/mod:1.2.3')).toEqual({
      external: true,
      referenceType: 'br',
      immutable: true,
    });
    expect(classifyExternalReference(`br:registry.example.com/team/mod@sha256:${DIGEST}`)).toEqual({
      external: true,
      referenceType: 'br',
      immutable: true,
    });
    expect(classifyExternalReference('br:registry.example.com/team/mod:1.2.3-rc.1')).toEqual({
      external: true,
      referenceType: 'br',
      immutable: true,
    });
  });

  it('classifies mutable br tags and ts version-bearing or unversioned refs', () => {
    expect(classifyExternalReference('br:registry.example.com/team/mod:latest')).toMatchObject({
      external: true,
      immutable: false,
    });
    expect(classifyExternalReference('br:registry.example.com/team/mod:v1')).toMatchObject({
      external: true,
      immutable: false,
    });
    expect(classifyExternalReference('br:registry.example.com/team/mod')).toMatchObject({
      external: true,
      immutable: false,
    });
    expect(
      classifyExternalReference('ts:00000000-0000-0000-0000-000000000000/westeurope/spec:1.0.0'),
    ).toEqual({
      external: true,
      referenceType: 'ts',
      immutable: true,
    });
    expect(
      classifyExternalReference('ts:00000000-0000-0000-0000-000000000000/westeurope/spec'),
    ).toMatchObject({
      external: true,
      immutable: false,
    });
    expect(classifyExternalReference('./local.bicep')).toEqual({ external: false });
  });
});

describe('analyzeProjectReferences', () => {
  it('resolves nested project dependencies, shared files, and loaded files', () => {
    const root = nestedWorkspace();
    writeFile(root, 'shared/config.json', '{}');
    writeFile(
      root,
      'infra/loader.bicep',
      "var config = loadTextContent('../shared/config.json')\n",
    );
    writeFile(
      root,
      'infra/modules/workbook.bicep',
      "var json = loadTextContent('../workbook.json')\n",
    );
    writeFile(root, 'infra/workbook.json', '{}');
    const { descriptors } = discoverBicepProjectDescriptors(root, [
      'infra/bicep.project.json',
      'infra/modules/bicep.project.json',
    ]);
    const analysis = analyzeProjectReferences(root, descriptors[0], descriptors);
    expect(analysis.errors).toEqual([]);
    expect(analysis.diagnostics).toEqual([]);
    expect(analysis.cacheable).toBe(true);
    expect(analysis.files).toEqual([
      'infra/_types.bicep',
      'infra/loader.bicep',
      'infra/main.bicep',
    ]);
    expect(
      analysis.localReferences.map((reference) => ({
        specifier: reference.specifier,
        resolvedPath: reference.resolvedPath,
        ownerRoot: reference.ownerRoot,
      })),
    ).toEqual([
      {
        specifier: '../shared/config.json',
        resolvedPath: 'shared/config.json',
        ownerRoot: undefined,
      },
      { specifier: './_types.bicep', resolvedPath: 'infra/_types.bicep', ownerRoot: 'infra' },
      {
        specifier: './modules/storage.bicep',
        resolvedPath: 'infra/modules/storage.bicep',
        ownerRoot: 'infra/modules',
      },
    ]);
    expect(analysis.sharedFileInputs).toEqual(['shared/config.json']);

    const childAnalysis = analyzeProjectReferences(root, descriptors[1], descriptors);
    expect(childAnalysis.errors).toEqual([]);
    expect(childAnalysis.localReferences[0]).toMatchObject({
      specifier: '../_types.bicep',
      resolvedPath: 'infra/_types.bicep',
      ownerRoot: 'infra',
    });
    expect(childAnalysis.cacheable).toBe(true);
  });

  it('reports unresolved, escaping, unsupported, dynamic, and mutable external references', () => {
    const root = makeWorkspace();
    writeFile(root, 'infra/bicep.project.json', '{"name":"infra"}');
    writeFile(
      root,
      'infra/main.bicep',
      [
        "module missing './missing.bicep' = {}",
        "module escape '../../outside.bicep' = {}",
        "module unsupported 'http://example.com/mod.bicep' = {}",
        'var dynamic = loadTextContent(dynamicPath)',
        "module mutable 'br:registry.example.com/team/mod:latest' = {}",
        "module pinned 'br:registry.example.com/team/mod:1.2.3' = {}",
      ].join('\n'),
    );
    const { descriptors } = discoverBicepProjectDescriptors(root, ['infra/bicep.project.json']);
    const analysis = analyzeProjectReferences(root, descriptors[0], descriptors);
    expect(analysis.cacheable).toBe(false);
    expect(analysis.externalReferences).toHaveLength(2);
    expect(analysis.externalReferences.map((reference) => reference.immutable)).toEqual([
      false,
      true,
    ]);
    expect(analysis.errors.join('\n')).toContain(
      'unresolved local module reference "./missing.bicep"',
    );
    expect(analysis.errors.join('\n')).toContain('escapes the workspace root');
    expect(analysis.errors.join('\n')).toContain('unsupported reference scheme');
    expect(analysis.diagnostics.join('\n')).toContain('not a string literal');
    expect(analysis.diagnostics.join('\n')).toContain('is not immutable');
    expect(analysis.sharedFileInputs).toEqual([]);
  });
});

describe('bicepConfigInputPatterns', () => {
  it('includes project ancestors and the workspace root config', () => {
    expect(bicepConfigInputPatterns('infra/modules')).toEqual([
      '{workspaceRoot}/infra/modules/bicepconfig.json',
      '{workspaceRoot}/infra/bicepconfig.json',
      '{workspaceRoot}/bicepconfig.json',
    ]);
    expect(bicepConfigInputPatterns('.')).toEqual(['{workspaceRoot}/bicepconfig.json']);
  });
});

describe('createDependencies', () => {
  it('infers project-level edges for direct, nested, and transitive references', () => {
    const root = nestedWorkspace();
    const dependencies = createDependencies(undefined, {
      workspaceRoot: root,
      projects: {
        infra: { root: 'infra', tags: ['platform:bicep'] },
        'infra-modules': { root: 'infra/modules', tags: ['platform:bicep'] },
      },
    });
    expect(dependencies).toEqual([
      {
        source: 'infra',
        target: 'infra-modules',
        type: 'static',
        sourceFile: 'infra/main.bicep',
      },
      {
        source: 'infra-modules',
        target: 'infra',
        type: 'static',
        sourceFile: 'infra/modules/storage.bicep',
      },
    ]);
  });

  it('infers edges from parameter using declarations', () => {
    const root = makeWorkspace();
    writeFile(root, 'infra/bicep.project.json', '{"name":"infra"}');
    writeFile(root, 'infra/main.bicep', '');
    writeFile(root, 'params/bicep.project.json', '{"name":"params"}');
    writeFile(root, 'params/shared.bicepparam', "using '../infra/main.bicep'\n");
    const dependencies = createDependencies(undefined, {
      workspaceRoot: root,
      projects: {
        infra: { root: 'infra', tags: ['platform:bicep'] },
        params: { root: 'params', tags: ['platform:bicep'] },
      },
    });
    expect(dependencies).toEqual([
      {
        source: 'params',
        target: 'infra',
        type: 'static',
        sourceFile: 'params/shared.bicepparam',
      },
    ]);
  });

  it('returns no edges for same-project references or no Bicep projects', () => {
    const root = makeWorkspace();
    writeFile(root, 'infra/bicep.project.json', '{"name":"infra"}');
    writeFile(root, 'infra/main.bicep', "module child './child.bicep' = {}\n");
    writeFile(root, 'infra/child.bicep', '');
    expect(
      createDependencies(undefined, {
        workspaceRoot: root,
        projects: { infra: { root: 'infra', tags: ['platform:bicep'] } },
      }),
    ).toEqual([]);
    expect(
      createDependencies(undefined, {
        workspaceRoot: root,
        projects: { app: { root: 'app', tags: ['platform:angular'] } },
      }),
    ).toEqual([]);
  });
});

describe('createNodes cache and diagnostic model', () => {
  it('propagates uncacheable external fallback to dependent projects', async () => {
    vi.spyOn(console, 'warn').mockImplementation(() => undefined);
    const root = nestedWorkspace();
    writeFile(
      root,
      'infra/modules/storage.bicep',
      "module mutable 'br:registry.example.com/team/mod:latest' = {}\n",
    );
    const results = await createNodes[1](
      ['infra/bicep.project.json', 'infra/modules/bicep.project.json'],
      undefined,
      { workspaceRoot: root, nxJsonConfiguration: {} },
    );
    const projects = Object.fromEntries(results.map(([file, result]) => [file, result.projects]));
    const infraProject = projects['infra/bicep.project.json'].infra;
    const childProject = projects['infra/modules/bicep.project.json']['infra/modules'];
    expect((infraProject.metadata as any).bicep.cacheable).toBe(false);
    expect((childProject.metadata as any).bicep.cacheable).toBe(false);
    expect((infraProject.targets as any).build.cache).toBe(false);
    expect((infraProject.targets as any).lint.cache).toBe(false);
    expect((infraProject.targets as any)['format:check'].cache).toBe(false);
    expect((childProject.targets as any).build.cache).toBe(false);
    expect((childProject.metadata as any).bicep.diagnostics.join('\n')).toContain(
      'is not immutable',
    );
  });

  it('adds shared file and bicepconfig inputs while keeping deterministic cacheability', async () => {
    const root = nestedWorkspace();
    writeFile(root, 'shared/config.json', '{}');
    writeFile(
      root,
      'infra/loader.bicep',
      "var config = loadTextContent('../shared/config.json')\n",
    );
    writeFile(root, 'bicepconfig.json', '{}');
    writeFile(root, 'infra/bicepconfig.json', '{}');
    const results = await createNodes[1](['infra/bicep.project.json'], undefined, {
      workspaceRoot: root,
      nxJsonConfiguration: {},
    });
    const project = results[0][1].projects.infra;
    expect((project.metadata as any).bicep.cacheable).toBe(true);
    const inputs = (project.targets as any).build.inputs;
    expect(inputs).toContain('{workspaceRoot}/shared/config.json');
    expect(inputs).toContain('{workspaceRoot}/infra/bicepconfig.json');
    expect(inputs).toContain('{workspaceRoot}/bicepconfig.json');
    expect(inputs).toContainEqual({ runtime: 'bicep --version' });
    expect(inputs).toContain('^default');
  });

  it('collects shared file inputs transitively from dependency projects', async () => {
    const root = nestedWorkspace();
    writeFile(root, 'shared/config.json', '{}');
    writeFile(
      root,
      'infra/modules/storage.bicep',
      "var cfg = loadTextContent('../../shared/config.json')\n",
    );
    const results = await createNodes[1](
      ['infra/bicep.project.json', 'infra/modules/bicep.project.json'],
      undefined,
      { workspaceRoot: root, nxJsonConfiguration: {} },
    );
    const parent = results.find(([file]) => file === 'infra/bicep.project.json')![1].projects.infra;
    const child = results.find(([file]) => file === 'infra/modules/bicep.project.json')![1]
      .projects['infra/modules'];
    expect((parent.targets as any).build.inputs).toContain('{workspaceRoot}/shared/config.json');
    expect((child.targets as any).build.inputs).toContain('{workspaceRoot}/shared/config.json');
  });

  it('keeps independent projects cacheable while marking unresolved projects uncacheable', async () => {
    vi.spyOn(console, 'warn').mockImplementation(() => undefined);
    const root = makeWorkspace();
    writeFile(root, 'broken/bicep.project.json', '{"name":"broken"}');
    writeFile(root, 'broken/main.bicep', "module missing './missing.bicep' = {}\n");
    writeFile(root, 'good/bicep.project.json', '{"name":"good"}');
    writeFile(root, 'good/main.bicep', '');
    const results = await createNodes[1](
      ['broken/bicep.project.json', 'good/bicep.project.json'],
      undefined,
      { workspaceRoot: root, nxJsonConfiguration: {} },
    );
    const broken = results.find(([file]) => file.includes('broken'))![1].projects.broken;
    const good = results.find(([file]) => file.includes('good'))![1].projects.good;
    expect((broken.metadata as any).bicep.cacheable).toBe(false);
    expect((broken.targets as any).build.cache).toBe(false);
    expect((broken.metadata as any).bicep.diagnostics.join('\n')).toContain('missing.bicep');
    expect((good.metadata as any).bicep.cacheable).toBe(true);
    expect((good.targets as any).build.cache).toBe(true);
  });
});
