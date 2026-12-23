import { existsSync, readFileSync, readdirSync } from 'node:fs';
import { join } from 'node:path';
import { globToRegExp, validateGlob } from './glob.js';
import {
  BICEP_PLATFORM_TAG,
  MANIFEST_FILENAME,
  parseManifestContent,
  type BicepProjectDescriptor,
} from './manifest.js';

export const DEFAULT_EXCLUDED_DIRS = [
  '.git',
  '.nx',
  'bin',
  'build',
  'coverage',
  'dist',
  'node_modules',
  'obj',
  'vendor',
];

export const DEFAULT_INCLUDE_GLOBS = ['**/*.bicep', '**/*.bicepparam'];
export const DEFAULT_EXCLUDE_GLOBS = DEFAULT_EXCLUDED_DIRS.map((dir) => `**/${dir}/**`);

export const EXPLICIT_PROJECT_FILES = ['project.json', 'angular.json'];

export function compareStrings(left: string, right: string): number {
  return left.localeCompare(right);
}

export function normalizePosixPath(input: string): string {
  let normalized = input.replaceAll('\\', '/');
  while (normalized.startsWith('./')) {
    normalized = normalized.slice(2);
  }
  while (normalized.length > 1 && normalized.endsWith('/')) {
    normalized = normalized.slice(0, -1);
  }
  return normalized;
}

export function hasExplicitNxProjectConfig(workspaceRoot: string, projectRoot: string): boolean {
  const absoluteRoot = projectRoot === '.' ? workspaceRoot : join(workspaceRoot, projectRoot);
  for (const filename of EXPLICIT_PROJECT_FILES) {
    if (existsSync(join(absoluteRoot, filename))) {
      return true;
    }
  }
  const packageJson = join(absoluteRoot, 'package.json');
  if (!existsSync(packageJson)) {
    return false;
  }
  try {
    const parsed = JSON.parse(readFileSync(packageJson, 'utf8')) as Record<string, unknown>;
    return typeof parsed.nx === 'object' && parsed.nx !== null;
  } catch {
    return false;
  }
}

function manifestPathToRoot(manifestPath: string): string {
  const normalized = normalizePosixPath(manifestPath);
  const slash = normalized.lastIndexOf('/');
  if (slash === -1) {
    return '.';
  }
  return normalized.slice(0, slash) || '.';
}

function validateManifestGlobs(descriptor: BicepProjectDescriptor, errors: string[]): void {
  for (const [field, patterns] of [
    ['include', descriptor.include],
    ['exclude', descriptor.exclude],
  ] as const) {
    for (const pattern of patterns) {
      const error = validateGlob(pattern);
      if (error) {
        errors.push(`${descriptor.manifestPath}: invalid ${field} glob "${pattern}" (${error}).`);
      }
    }
  }
}

function buildDescriptor(
  workspaceRoot: string,
  manifestPath: string,
  errors: string[],
): BicepProjectDescriptor | null {
  const normalizedManifestPath = normalizePosixPath(manifestPath);
  const absoluteManifestPath = join(workspaceRoot, normalizedManifestPath);
  let content: string;
  try {
    content = readFileSync(absoluteManifestPath, 'utf8');
  } catch (error) {
    const detail = error instanceof Error ? error.message : String(error);
    errors.push(`${normalizedManifestPath}: unable to read manifest (${detail}).`);
    return null;
  }
  const parsed = parseManifestContent(content, normalizedManifestPath);
  if (!parsed.manifest) {
    errors.push(...parsed.errors);
    return null;
  }
  const root = manifestPathToRoot(normalizedManifestPath);
  if (hasExplicitNxProjectConfig(workspaceRoot, root)) {
    errors.push(
      `${normalizedManifestPath}: project root "${root}" already has an explicit Nx project configuration; remove the duplicate config or the Bicep manifest.`,
    );
    return null;
  }
  const descriptor: BicepProjectDescriptor = {
    name: parsed.manifest.name,
    root,
    manifestPath: normalizedManifestPath,
    include: parsed.manifest.include ?? [...DEFAULT_INCLUDE_GLOBS],
    exclude: [...DEFAULT_EXCLUDE_GLOBS, ...(parsed.manifest.exclude ?? [])],
    tags: [...(parsed.manifest.tags ?? [])],
  };
  validateManifestGlobs(descriptor, errors);
  return descriptor;
}

export interface DiscoveryResult {
  descriptors: BicepProjectDescriptor[];
  errors: string[];
}

function recordDuplicateIdentifiers(descriptors: BicepProjectDescriptor[], errors: string[]): void {
  const names = new Map<string, string>();
  const roots = new Map<string, string>();
  for (const descriptor of descriptors) {
    const existingName = names.get(descriptor.name);
    if (existingName) {
      errors.push(
        `${descriptor.manifestPath}: duplicate project name "${descriptor.name}" (already declared by ${existingName}).`,
      );
    } else {
      names.set(descriptor.name, descriptor.manifestPath);
    }
    const existingRoot = roots.get(descriptor.root);
    if (existingRoot) {
      errors.push(
        `${descriptor.manifestPath}: duplicate project root "${descriptor.root}" (already declared by ${existingRoot}).`,
      );
    } else {
      roots.set(descriptor.root, descriptor.manifestPath);
    }
  }
}

export function discoverBicepProjectDescriptors(
  workspaceRoot: string,
  manifestFiles: readonly string[],
): DiscoveryResult {
  const errors: string[] = [];
  const uniqueManifests = [...new Set(manifestFiles.map((file) => normalizePosixPath(file)))].sort(
    compareStrings,
  );
  const descriptors: BicepProjectDescriptor[] = [];

  for (const manifestPath of uniqueManifests) {
    const descriptor = buildDescriptor(workspaceRoot, manifestPath, errors);
    if (descriptor) {
      descriptors.push(descriptor);
    }
  }
  recordDuplicateIdentifiers(descriptors, errors);
  return { descriptors, errors };
}

function isUnderNestedProjectRoot(
  workspaceRelativePath: string,
  projectRoot: string,
  nestedRoots: string[],
): boolean {
  return nestedRoots.some((nestedRoot) => {
    if (nestedRoot === projectRoot) {
      return false;
    }
    if (projectRoot !== '.' && !nestedRoot.startsWith(`${projectRoot}/`)) {
      return false;
    }
    return (
      workspaceRelativePath === nestedRoot || workspaceRelativePath.startsWith(`${nestedRoot}/`)
    );
  });
}

interface OwnershipScanState {
  workspaceRoot: string;
  descriptor: BicepProjectDescriptor;
  nestedRoots: string[];
  includeRegexes: RegExp[];
  excludeRegexes: RegExp[];
  ownedRelativeToProject: string[];
}

function shouldSkipDirectory(
  state: OwnershipScanState,
  entryName: string,
  entryPath: string,
  workspaceRelative: string,
): boolean {
  if (DEFAULT_EXCLUDED_DIRS.includes(entryName)) {
    return true;
  }
  if (isUnderNestedProjectRoot(workspaceRelative, state.descriptor.root, state.nestedRoots)) {
    return true;
  }
  return (
    existsSync(join(entryPath, MANIFEST_FILENAME)) ||
    hasExplicitNxProjectConfig(state.workspaceRoot, workspaceRelative)
  );
}

function isOwnedBicepFile(
  state: OwnershipScanState,
  entryName: string,
  projectRelative: string,
): boolean {
  if (!/\.(bicep|bicepparam)$/.test(entryName)) {
    return false;
  }
  if (!state.includeRegexes.some((regex) => regex.test(projectRelative))) {
    return false;
  }
  return !state.excludeRegexes.some((regex) => regex.test(projectRelative));
}

function scanOwnedFiles(
  state: OwnershipScanState,
  directory: string,
  relativeFromProject: string,
): void {
  for (const entry of readdirSync(directory, { withFileTypes: true })) {
    const entryName = entry.name;
    const entryPath = join(directory, entryName);
    const projectRelative = relativeFromProject ? `${relativeFromProject}/${entryName}` : entryName;
    const workspaceRelative =
      state.descriptor.root === '.'
        ? projectRelative
        : `${state.descriptor.root}/${projectRelative}`;
    if (entry.isDirectory()) {
      if (!shouldSkipDirectory(state, entryName, entryPath, workspaceRelative)) {
        scanOwnedFiles(state, entryPath, projectRelative);
      }
      continue;
    }
    if (entry.isFile() && isOwnedBicepFile(state, entryName, projectRelative)) {
      state.ownedRelativeToProject.push(projectRelative);
    }
  }
}

export function findOwnedBicepFiles(
  workspaceRoot: string,
  descriptor: BicepProjectDescriptor,
  allRoots: string[] = [descriptor.root],
): string[] {
  const absoluteRoot =
    descriptor.root === '.' ? workspaceRoot : join(workspaceRoot, descriptor.root);
  if (!existsSync(absoluteRoot)) {
    return [];
  }
  const state: OwnershipScanState = {
    workspaceRoot,
    descriptor,
    nestedRoots: allRoots.filter((root) => root !== descriptor.root),
    includeRegexes: descriptor.include.map((pattern) => globToRegExp(pattern)),
    excludeRegexes: descriptor.exclude.map((pattern) => globToRegExp(pattern)),
    ownedRelativeToProject: [],
  };
  scanOwnedFiles(state, absoluteRoot, '');
  return state.ownedRelativeToProject.sort(compareStrings);
}

export function findProjectManifestPaths(workspaceRoot: string, projectRoot: string): string[] {
  const absoluteRoot = projectRoot === '.' ? workspaceRoot : join(workspaceRoot, projectRoot);
  if (!existsSync(absoluteRoot)) {
    return [];
  }
  const normalizedRoot = projectRoot === '.' ? '' : normalizePosixPath(projectRoot);
  const manifests: string[] = [];
  const walk = (directory: string, relativeFromRoot: string): void => {
    for (const entry of readdirSync(directory, { withFileTypes: true })) {
      const entryPath = join(directory, entry.name);
      const relativePath = relativeFromRoot ? `${relativeFromRoot}/${entry.name}` : entry.name;
      if (entry.isDirectory()) {
        if (!DEFAULT_EXCLUDED_DIRS.includes(entry.name)) {
          walk(entryPath, relativePath);
        }
        continue;
      }
      if (entry.isFile() && entry.name === MANIFEST_FILENAME) {
        manifests.push(normalizedRoot ? `${normalizedRoot}/${relativePath}` : relativePath);
      }
    }
  };
  walk(absoluteRoot, '');
  return manifests.sort(compareStrings);
}

export function createBicepTargetInputs(): Array<string | { runtime: string }> {
  return [
    'default',
    '^default',
    '{workspaceRoot}/nx.json',
    '{workspaceRoot}/tools/nx-bicep/**/*',
    '{workspaceRoot}/tools/memwell-cli/**/*.go',
    '{workspaceRoot}/tools/memwell-cli/go.mod',
    '{workspaceRoot}/tools/memwell-cli/go.sum',
    { runtime: 'bicep --version' },
  ];
}

export function bicepConfigInputPatterns(projectRoot: string): string[] {
  const normalized = normalizePosixPath(projectRoot);
  const directories: string[] = [];
  if (normalized !== '.' && normalized !== '') {
    let current = normalized;
    while (current.length > 0) {
      directories.push(current);
      const slash = current.lastIndexOf('/');
      current = slash === -1 ? '' : current.slice(0, slash);
    }
  }
  directories.push('');
  return directories.map((directory) =>
    directory
      ? `{workspaceRoot}/${directory}/bicepconfig.json`
      : '{workspaceRoot}/bicepconfig.json',
  );
}

export interface ProjectConfigurationOptions {
  sharedFileInputs?: string[];
  cacheable?: boolean;
  diagnostics?: string[];
}

export function createProjectConfiguration(
  descriptor: BicepProjectDescriptor,
  options: ProjectConfigurationOptions = {},
): Record<string, unknown> {
  const tags = [...new Set([BICEP_PLATFORM_TAG, ...descriptor.tags])];
  const cacheable = options.cacheable !== false;
  const rawInputs: Array<string | { runtime: string }> = [
    ...createBicepTargetInputs(),
    ...bicepConfigInputPatterns(descriptor.root),
    ...[...(options.sharedFileInputs ?? [])]
      .sort(compareStrings)
      .map((file) => `{workspaceRoot}/${file}`),
  ];
  const inputs = rawInputs.filter(
    (value, index) => typeof value !== 'string' || rawInputs.indexOf(value) === index,
  );
  const toolDependency = { projects: ['memwell-cli'], target: 'build' };
  return {
    name: descriptor.name,
    root: descriptor.root,
    projectType: 'library',
    tags,
    metadata: {
      bicep: {
        cacheable,
        diagnostics: options.diagnostics ?? [],
      },
    },
    targets: {
      build: {
        executor: '@memorywell/nx-bicep:build',
        cache: cacheable,
        dependsOn: [toolDependency, '^build'],
        inputs,
      },
      lint: {
        executor: '@memorywell/nx-bicep:lint',
        cache: cacheable,
        dependsOn: [toolDependency, '^build'],
        inputs,
      },
      'format:check': {
        executor: '@memorywell/nx-bicep:format-check',
        cache: cacheable,
        dependsOn: [toolDependency],
        inputs,
      },
      format: {
        executor: '@memorywell/nx-bicep:format',
        cache: false,
        dependsOn: [toolDependency],
        inputs,
      },
    },
  };
}
