import { mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { afterEach, describe, expect, it } from 'vitest';
import {
  DEFAULT_INCLUDE_GLOBS,
  createProjectConfiguration,
  discoverBicepProjectDescriptors,
  findOwnedBicepFiles,
  hasExplicitNxProjectConfig,
} from './discovery.js';
import { MANIFEST_FILENAME, parseManifestContent } from './manifest.js';

const workspaceRoot = fileURLToPath(new URL('../../../', import.meta.url));
const tempDirs: string[] = [];

function makeTempDir(): string {
  const dir = mkdtempSync(join(tmpdir(), 'nx-bicep-'));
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

describe('parseManifestContent', () => {
  it('parses a minimal manifest and defaults optional fields', () => {
    const result = parseManifestContent(
      JSON.stringify({ name: 'infra' }),
      'infra/bicep.project.json',
    );
    expect(result.errors).toEqual([]);
    expect(result.manifest).toEqual({
      name: 'infra',
      include: undefined,
      exclude: undefined,
      tags: undefined,
    });
  });

  it('accepts include/exclude/tags and $schema', () => {
    const result = parseManifestContent(
      JSON.stringify({
        $schema: './bicep.project.schema.json',
        name: ' shared-infra ',
        include: ['modules/**'],
        exclude: ['legacy/**'],
        tags: ['scope:shared', 'type:infra'],
      }),
      'infra/bicep.project.json',
    );
    expect(result.errors).toEqual([]);
    expect(result.manifest).toEqual({
      name: 'shared-infra',
      include: ['modules/**'],
      exclude: ['legacy/**'],
      tags: ['scope:shared', 'type:infra'],
    });
  });

  it('rejects invalid JSON, non-objects, missing names and unknown fields', () => {
    expect(parseManifestContent('{', 'x/bicep.project.json').errors[0]).toContain('invalid JSON');
    expect(parseManifestContent('[]', 'x/bicep.project.json').errors[0]).toContain('JSON object');
    expect(parseManifestContent('{}', 'x/bicep.project.json').errors[0]).toContain(
      '"name" is required',
    );
    expect(parseManifestContent('{"name":"  "}', 'x/bicep.project.json').errors[0]).toContain(
      '"name" is required',
    );
    const unknown = parseManifestContent(
      '{"name":"infra","projects":["a"]}',
      'x/bicep.project.json',
    );
    expect(unknown.errors[0]).toContain('unknown manifest field "projects"');
  });

  it('validates optional string arrays', () => {
    const badInclude = parseManifestContent(
      '{"name":"infra","include":"**/*.bicep"}',
      'x/bicep.project.json',
    );
    expect(badInclude.errors[0]).toContain('"include" must be an array');
    const badTags = parseManifestContent('{"name":"infra","tags":[1]}', 'x/bicep.project.json');
    expect(badTags.errors[0]).toContain('"tags" entries must be non-empty strings');
    const emptyNameEntry = parseManifestContent(
      '{"name":"infra","exclude":[""]}',
      'x/bicep.project.json',
    );
    expect(emptyNameEntry.errors[0]).toContain('"exclude" entries must be non-empty strings');
  });
});

describe('discoverBicepProjectDescriptors', () => {
  it('discovers the real workspace infra project', () => {
    const result = discoverBicepProjectDescriptors(workspaceRoot, ['infra/bicep.project.json']);
    expect(result.errors).toEqual([]);
    expect(result.descriptors).toHaveLength(1);
    expect(result.descriptors[0]).toMatchObject({
      name: 'infra',
      root: 'infra',
      manifestPath: 'infra/bicep.project.json',
      tags: ['scope:infra'],
      include: DEFAULT_INCLUDE_GLOBS,
    });
    expect(result.descriptors[0].exclude).toContain('**/node_modules/**');
  });

  it('finds all owned infra templates and parameters in the real workspace', () => {
    const { descriptors } = discoverBicepProjectDescriptors(workspaceRoot, [
      'infra/bicep.project.json',
    ]);
    const owned = findOwnedBicepFiles(workspaceRoot, descriptors[0], ['infra']);
    expect(owned).toContain('foundation.bicep');
    expect(owned).toContain('eventgrid.bicep');
    expect(owned).toContain('modules/workbook.bicep');
    expect(owned).toContain('shared.bicepparam');
    expect(owned).not.toContain('modules/workbook.json');
    expect(owned.every((file) => /\.(bicep|bicepparam)$/.test(file))).toBe(true);
  });

  it('normalizes manifest paths and sorts descriptors deterministically', () => {
    const root = makeTempDir();
    writeFile(root, 'zeta/bicep.project.json', '{"name":"zeta"}');
    writeFile(
      root,
      'alpha/bicep.project.json',
      '{"name":"alpha","tags":["scope:infra","platform:tools"]}',
    );
    const result = discoverBicepProjectDescriptors(root, [
      './zeta/bicep.project.json',
      'alpha/bicep.project.json',
      'zeta/bicep.project.json',
    ]);
    expect(result.errors).toEqual([]);
    expect(result.descriptors.map((item) => item.name)).toEqual(['alpha', 'zeta']);
    const configuration = createProjectConfiguration(result.descriptors[0]);
    expect(configuration).toMatchObject({
      name: 'alpha',
      root: 'alpha',
      projectType: 'library',
      tags: ['platform:bicep', 'scope:infra', 'platform:tools'],
    });
    expect(Object.keys(configuration.targets as Record<string, unknown>)).toEqual([
      'build',
      'lint',
      'format:check',
      'format',
    ]);
  });

  it('supports nested manifests', () => {
    const root = makeTempDir();
    writeFile(root, 'infra/bicep.project.json', '{"name":"infra"}');
    writeFile(root, 'infra/modules/bicep.project.json', '{"name":"infra-modules"}');
    const result = discoverBicepProjectDescriptors(root, [
      'infra/bicep.project.json',
      'infra/modules/bicep.project.json',
    ]);
    expect(result.errors).toEqual([]);
    expect(result.descriptors.map((item) => item.root)).toEqual(['infra', 'infra/modules']);
  });

  it('reports duplicate names and unreadable manifests', () => {
    const root = makeTempDir();
    writeFile(root, 'one/bicep.project.json', '{"name":"same"}');
    writeFile(root, 'two/bicep.project.json', '{"name":"same"}');
    const duplicates = discoverBicepProjectDescriptors(root, [
      'one/bicep.project.json',
      'two/bicep.project.json',
    ]);
    expect(duplicates.errors.join('\n')).toContain('duplicate project name "same"');
    const missing = discoverBicepProjectDescriptors(root, ['missing/bicep.project.json']);
    expect(missing.errors[0]).toContain('unable to read manifest');
  });

  it('rejects invalid globs and duplicate explicit Nx project configs', () => {
    const root = makeTempDir();
    writeFile(root, 'bad/bicep.project.json', '{"name":"bad","include":["../outside.bicep"]}');
    const badGlob = discoverBicepProjectDescriptors(root, ['bad/bicep.project.json']);
    expect(badGlob.errors.join('\n')).toContain('invalid include glob "../outside.bicep"');

    writeFile(root, 'collide/project.json', '{"name":"collide"}');
    writeFile(root, 'collide/bicep.project.json', '{"name":"collide-bicep"}');
    const collision = discoverBicepProjectDescriptors(root, ['collide/bicep.project.json']);
    expect(collision.errors.join('\n')).toContain(
      'already has an explicit Nx project configuration',
    );
  });
});

describe('hasExplicitNxProjectConfig', () => {
  it('detects project.json, angular.json and package.json nx config', () => {
    const root = makeTempDir();
    writeFile(root, 'a/project.json', '{}');
    writeFile(root, 'b/angular.json', '{}');
    writeFile(root, 'c/package.json', '{"nx":{}}');
    writeFile(root, 'd/package.json', '{}');
    expect(hasExplicitNxProjectConfig(root, 'a')).toBe(true);
    expect(hasExplicitNxProjectConfig(root, 'b')).toBe(true);
    expect(hasExplicitNxProjectConfig(root, 'c')).toBe(true);
    expect(hasExplicitNxProjectConfig(root, 'd')).toBe(false);
  });
});

describe('findOwnedBicepFiles', () => {
  it('returns sorted owned templates and params while skipping default ignored trees', () => {
    const root = makeTempDir();
    writeFile(root, 'infra/bicep.project.json', '{"name":"infra"}');
    writeFile(root, 'infra/main.bicep', 'targetScope = "subscription"');
    writeFile(root, 'infra/shared.bicepparam', "using './main.bicep'");
    writeFile(root, 'infra/modules/storage.bicep', '');
    writeFile(root, 'infra/modules/workbook.json', '{}');
    writeFile(root, 'infra/node_modules/pkg/vendor.bicep', '');
    writeFile(root, 'infra/dist/generated.bicep', '');
    writeFile(root, 'infra/build/out.bicep', '');
    writeFile(root, 'infra/vendor/thirdparty.bicep', '');
    const { descriptors } = discoverBicepProjectDescriptors(root, ['infra/bicep.project.json']);
    expect(findOwnedBicepFiles(root, descriptors[0], ['infra'])).toEqual([
      'main.bicep',
      'modules/storage.bicep',
      'shared.bicepparam',
    ]);
  });

  it('carves nested manifests and explicit project roots out of parent ownership', () => {
    const root = makeTempDir();
    writeFile(root, 'infra/bicep.project.json', '{"name":"infra"}');
    writeFile(root, 'infra/main.bicep', '');
    writeFile(root, 'infra/modules/bicep.project.json', '{"name":"infra-modules"}');
    writeFile(root, 'infra/modules/storage.bicep', '');
    writeFile(root, 'infra/web/project.json', '{"name":"web"}');
    writeFile(root, 'infra/web/site.bicep', '');
    writeFile(root, 'infra/excluded/legacy.bicep', '');
    const descriptors = discoverBicepProjectDescriptors(root, [
      'infra/bicep.project.json',
      'infra/modules/bicep.project.json',
    ]).descriptors;
    const roots = descriptors.map((item) => item.root);
    expect(findOwnedBicepFiles(root, descriptors[0], roots)).toEqual([
      'excluded/legacy.bicep',
      'main.bicep',
    ]);
    expect(findOwnedBicepFiles(root, descriptors[1], roots)).toEqual(['storage.bicep']);
  });

  it('honours include and exclude globs', () => {
    const root = makeTempDir();
    writeFile(
      root,
      'infra/bicep.project.json',
      JSON.stringify({
        name: 'infra',
        include: ['entries/**/*.bicep', '**/*.bicepparam'],
        exclude: ['entries/legacy/**'],
      }),
    );
    writeFile(root, 'infra/entries/main.bicep', '');
    writeFile(root, 'infra/entries/legacy/old.bicep', '');
    writeFile(root, 'infra/modules/shared.bicep', '');
    writeFile(root, 'infra/params/shared.bicepparam', '');
    const { descriptors } = discoverBicepProjectDescriptors(root, ['infra/bicep.project.json']);
    expect(findOwnedBicepFiles(root, descriptors[0], ['infra'])).toEqual([
      'entries/main.bicep',
      'params/shared.bicepparam',
    ]);
  });

  it('ignores files without a Bicep manifest and treats a root manifest safely', () => {
    const root = makeTempDir();
    writeFile(root, 'infra/main.bicep', '');
    expect(discoverBicepProjectDescriptors(root, []).descriptors).toEqual([]);
    writeFile(root, MANIFEST_FILENAME, '{"name":"root"}');
    const rootManifest = discoverBicepProjectDescriptors(root, [MANIFEST_FILENAME]);
    expect(rootManifest.errors).toEqual([]);
    expect(rootManifest.descriptors[0].root).toBe('.');
  });
});

describe('manifest file constants', () => {
  it('uses the documented manifest filename', () => {
    expect(MANIFEST_FILENAME).toBe('bicep.project.json');
    expect(readFileSync(join(workspaceRoot, 'infra', MANIFEST_FILENAME), 'utf8')).toContain(
      '"infra"',
    );
  });
});
