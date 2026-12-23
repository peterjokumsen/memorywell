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

export function normalizePosixPath(input: string): string {
  return input.split('\\').join('/').replace(/^\.\//, '').replace(/\/+$/, '');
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

export function discoverBicepProjectDescriptors(
  workspaceRoot: string,
  manifestFiles: readonly string[],
): DiscoveryResult {
  const errors: string[] = [];
  const uniqueManifests = [...new Set(manifestFiles.map(normalizePosixPath))].sort();
  const descriptors: BicepProjectDescriptor[] = [];

  for (const manifestPath of uniqueManifests) {
    const descriptor = buildDescriptor(workspaceRoot, manifestPath, errors);
    if (descriptor) {
      descriptors.push(descriptor);
    }
  }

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

export function findOwnedBicepFiles(
  workspaceRoot: string,
  descriptor: BicepProjectDescriptor,
  allRoots: string[] = [descriptor.root],
): string[] {
  const ownedRelativeToProject: string[] = [];
  const absoluteRoot =
    descriptor.root === '.' ? workspaceRoot : join(workspaceRoot, descriptor.root);
  if (!existsSync(absoluteRoot)) {
    return ownedRelativeToProject;
  }
  const nestedRoots = allRoots.filter((root) => root !== descriptor.root);
  const includeRegexes = descriptor.include.map((pattern) => globToRegExp(pattern));
  const excludeRegexes = descriptor.exclude.map((pattern) => globToRegExp(pattern));

  const walk = (directory: string, relativeFromProject: string): void => {
    for (const entry of readdirSync(directory, { withFileTypes: true })) {
      const entryName = entry.name;
      const entryPath = join(directory, entryName);
      const projectRelative = relativeFromProject
        ? `${relativeFromProject}/${entryName}`
        : entryName;
      const workspaceRelative =
        descriptor.root === '.' ? projectRelative : `${descriptor.root}/${projectRelative}`;
      if (entry.isDirectory()) {
        if (DEFAULT_EXCLUDED_DIRS.includes(entryName)) {
          continue;
        }
        if (isUnderNestedProjectRoot(workspaceRelative, descriptor.root, nestedRoots)) {
          continue;
        }
        if (
          existsSync(join(entryPath, MANIFEST_FILENAME)) ||
          hasExplicitNxProjectConfig(workspaceRoot, workspaceRelative)
        ) {
          continue;
        }
        walk(entryPath, projectRelative);
        continue;
      }
      if (!entry.isFile() || !/\.(bicep|bicepparam)$/.test(entryName)) {
        continue;
      }
      if (!includeRegexes.some((regex) => regex.test(projectRelative))) {
        continue;
      }
      if (excludeRegexes.some((regex) => regex.test(projectRelative))) {
        continue;
      }
      ownedRelativeToProject.push(projectRelative);
    }
  };

  walk(absoluteRoot, '');
  return ownedRelativeToProject.sort();
}

export function createProjectConfiguration(
  descriptor: BicepProjectDescriptor,
): Record<string, unknown> {
  const tags = [...new Set([BICEP_PLATFORM_TAG, ...descriptor.tags])];
  return {
    name: descriptor.name,
    root: descriptor.root,
    projectType: 'library',
    tags,
  };
}
