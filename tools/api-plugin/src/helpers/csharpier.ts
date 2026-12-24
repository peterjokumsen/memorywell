import { existsSync, readdirSync, statSync } from 'node:fs';
import { extname, isAbsolute, join, relative, resolve, sep } from 'node:path';

const SUPPORTED_EXTENSIONS = new Set(['.cs', '.csx', '.csproj', '.props', '.targets', '.slnx']);

const IGNORED_DIRECTORIES = new Set([
  '.git',
  '.nx',
  'bin',
  'coverage',
  'dist',
  'node_modules',
  'obj',
  'TestResults',
]);

export type CSharpierMode = 'check' | 'format';

export interface CSharpierExecutorOptions {
  check?: boolean;
  files?: string[];
}

function isInside(parent: string, child: string): boolean {
  const rel = relative(parent, child);
  return rel !== '' && !rel.startsWith('..') && !isAbsolute(rel);
}

export function nestedProjectRoots(context: any, projectRoot: string): string[] {
  const workspaceRoot = resolve(context.root);
  const projects = Object.values(context?.projectsConfigurations?.projects ?? {}) as Array<{
    root?: string;
  }>;
  return projects
    .map((project) => resolve(workspaceRoot, project.root ?? ''))
    .filter((candidate) => isInside(projectRoot, candidate));
}

function collectOwnedFiles(
  directory: string,
  excludedRoots: Set<string>,
  workspaceRoot: string,
  files: string[],
): void {
  const entries = readdirSync(directory, { withFileTypes: true }).sort((left, right) =>
    left.name.localeCompare(right.name),
  );
  for (const entry of entries) {
    const absolutePath = join(directory, entry.name);
    if (entry.isSymbolicLink()) {
      continue;
    }
    if (entry.isDirectory()) {
      if (IGNORED_DIRECTORIES.has(entry.name) || excludedRoots.has(absolutePath)) {
        continue;
      }
      collectOwnedFiles(absolutePath, excludedRoots, workspaceRoot, files);
      continue;
    }
    if (entry.isFile() && SUPPORTED_EXTENSIONS.has(extname(entry.name).toLowerCase())) {
      files.push(toWorkspacePath(workspaceRoot, absolutePath));
    }
  }
}

function toWorkspacePath(workspaceRoot: string, absolutePath: string): string {
  return relative(workspaceRoot, absolutePath).split(sep).join('/');
}

function resolveExplicitFiles(workspaceRoot: string, configuredFiles: string[]): string[] {
  if (configuredFiles.length === 0) {
    throw new Error('CSharpier executor `files` option must contain at least one path.');
  }
  const files: string[] = [];
  for (const configuredFile of configuredFiles) {
    if (typeof configuredFile !== 'string' || configuredFile.trim() === '') {
      throw new Error('CSharpier executor `files` entries must be non-empty paths.');
    }
    const absolutePath = resolve(workspaceRoot, configuredFile);
    if (!isInside(workspaceRoot, absolutePath)) {
      throw new Error(`CSharpier path escapes the workspace root: ${configuredFile}`);
    }
    if (!existsSync(absolutePath) || !statSync(absolutePath).isFile()) {
      throw new Error(`CSharpier file does not exist: ${configuredFile}`);
    }
    files.push(toWorkspacePath(workspaceRoot, absolutePath));
  }
  return [...new Set(files)].sort((left, right) => left.localeCompare(right));
}

export function resolveFormatFiles(
  context: any,
  projectRoot: string,
  configuredFiles?: string[],
): string[] {
  const workspaceRoot = resolve(context.root);
  if (configuredFiles !== undefined) {
    return resolveExplicitFiles(workspaceRoot, configuredFiles);
  }
  const excludedRoots = new Set(nestedProjectRoots(context, projectRoot));
  const files: string[] = [];
  collectOwnedFiles(projectRoot, excludedRoots, workspaceRoot, files);
  return files;
}

export function buildCSharpierArgs(mode: CSharpierMode, files: string[]): string[] {
  return ['run', 'csharpier', '--', mode, ...files];
}

export function resolveCSharpierMode(options: CSharpierExecutorOptions | undefined): CSharpierMode {
  return options?.check === true ? 'check' : 'format';
}
