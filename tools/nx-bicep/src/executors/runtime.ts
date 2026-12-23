import { spawn } from 'node:child_process';
import { existsSync, mkdtempSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { analyzeProjectReferences, type ProjectReferenceAnalysis } from '../analysis.js';
import {
  compareStrings,
  discoverBicepProjectDescriptors,
  findOwnedBicepFiles,
  findProjectManifestPaths,
  normalizePosixPath,
} from '../discovery.js';
import type { BicepProjectDescriptor } from '../manifest.js';

export type BicepOperation = 'build' | 'lint' | 'format-check' | 'format';

export const MINIMUM_BICEP_VERSION = '0.48.1';
export const WORKSPACE_BICEP_VERSION = '0.48.1';
export const GO_BINARY_RELATIVE_PATH = 'tools/memwell-cli/dist/memwell';

export interface CommandResult {
  code: number | null;
  stdout: string;
  stderr: string;
  error?: Error;
}

export interface CommandOptions {
  cwd?: string;
  env?: Record<string, string | undefined>;
}

export interface BicepExecutorContext {
  root: string;
  projectName?: string;
  projectsConfigurations?: {
    projects?: Record<string, { root?: string }>;
  };
}

export interface BicepExecutorDeps {
  runCommand: (command: string, args: string[], options?: CommandOptions) => Promise<CommandResult>;
  makeTempDir: (prefix: string) => string;
  removeDir: (path: string) => void;
  fileExists: (path: string) => boolean;
  log: (message: string) => void;
  warn: (message: string) => void;
  error: (message: string) => void;
}

export interface BicepVersionCheck {
  ok: boolean;
  version?: string;
  warning?: string;
  error?: string;
}

function parseVersionTuple(version: string): [number, number, number] {
  const [major = 0, minor = 0, patch = 0] = version
    .split('.')
    .map((part) => Number.parseInt(part, 10) || 0);
  return [major, minor, patch];
}

export function compareVersions(left: string, right: string): number {
  const leftParts = parseVersionTuple(left);
  const rightParts = parseVersionTuple(right);
  for (let index = 0; index < 3; index += 1) {
    if (leftParts[index] !== rightParts[index]) {
      return leftParts[index] - rightParts[index];
    }
  }
  return 0;
}

export function parseBicepVersion(output: string): string | null {
  const match = /Bicep CLI version\s+(\d+\.\d+\.\d+)/i.exec(output);
  return match ? match[1] : null;
}

export function checkBicepVersion(output: string): BicepVersionCheck {
  const version = parseBicepVersion(output);
  if (!version) {
    return {
      ok: false,
      error:
        'Unable to determine the Bicep CLI version. Install the pinned workspace Bicep CLI (0.48.1 or newer) and re-run.',
    };
  }
  if (compareVersions(version, MINIMUM_BICEP_VERSION) < 0) {
    return {
      ok: false,
      version,
      error: `Bicep CLI ${version} is older than the required minimum ${MINIMUM_BICEP_VERSION}. Update the workspace toolchain and re-run.`,
    };
  }
  if (compareVersions(version, WORKSPACE_BICEP_VERSION) > 0) {
    return {
      ok: true,
      version,
      warning: `Bicep CLI ${version} is newer than the workspace toolchain pin ${WORKSPACE_BICEP_VERSION}; proceeding (cache inputs include the Bicep CLI version).`,
    };
  }
  return { ok: true, version };
}

export function runCommand(
  command: string,
  args: string[],
  options: CommandOptions = {},
): Promise<CommandResult> {
  return new Promise((resolve) => {
    const child = spawn(command, args, {
      cwd: options.cwd,
      env: options.env,
      stdio: ['ignore', 'pipe', 'pipe'],
    });
    let stdout = '';
    let stderr = '';
    child.stdout?.on('data', (chunk) => {
      stdout += String(chunk);
    });
    child.stderr?.on('data', (chunk) => {
      stderr += String(chunk);
    });
    child.once('error', (error) => {
      resolve({ code: null, stdout, stderr, error });
    });
    child.once('close', (code) => {
      resolve({ code, stdout, stderr });
    });
  });
}

const defaultDeps: BicepExecutorDeps = {
  runCommand,
  makeTempDir: (prefix) => mkdtempSync(join(tmpdir(), prefix)),
  removeDir: (path) => rmSync(path, { recursive: true, force: true }),
  fileExists: (path) => existsSync(path),
  log: (message) => console.log(message),
  warn: (message) => console.warn(message),
  error: (message) => console.error(message),
};

function resolveProjectRoot(context: BicepExecutorContext): string | null {
  const projectName = context.projectName;
  if (!projectName) {
    return null;
  }
  const project = context.projectsConfigurations?.projects?.[projectName];
  const root = project?.root;
  return root ? normalizePosixPath(root) || '.' : null;
}

function resolveDescriptorAndFiles(
  workspaceRoot: string,
  projectRoot: string,
): {
  descriptor?: BicepProjectDescriptor;
  descriptors: BicepProjectDescriptor[];
  files: string[];
  errors: string[];
} {
  const manifestPaths = findProjectManifestPaths(workspaceRoot, projectRoot);
  const { descriptors, errors } = discoverBicepProjectDescriptors(workspaceRoot, manifestPaths);
  if (errors.length > 0) {
    return { descriptors: [], files: [], errors };
  }
  const descriptor = descriptors.find((item) => item.root === projectRoot);
  if (!descriptor) {
    return {
      descriptors: [],
      files: [],
      errors: [
        `No bicep.project.json manifest found for project root "${projectRoot}". Add one to opt in to Bicep validation.`,
      ],
    };
  }
  const allRoots = descriptors.map((item) => item.root);
  const owned = findOwnedBicepFiles(workspaceRoot, descriptor, allRoots);
  const files = owned.map((file) => (projectRoot === '.' ? file : `${projectRoot}/${file}`));
  return { descriptor, descriptors, files, errors: [] };
}

function forwardOutput(result: CommandResult, deps: BicepExecutorDeps): void {
  if (result.stdout.trim().length > 0) {
    deps.log(result.stdout.trimEnd());
  }
  if (result.stderr.trim().length > 0) {
    deps.error(result.stderr.trimEnd());
  }
}

function formatCommandFailure(operation: BicepOperation, result: CommandResult): string {
  if (result.error) {
    return `Failed to run Bicep ${operation} via memwell-cli: ${result.error.message}`;
  }
  return `Bicep ${operation} failed with exit code ${result.code ?? 'unknown'}. See the validator output above.`;
}

function reportErrors(errors: string[], deps: BicepExecutorDeps): { success: false } {
  for (const error of errors) {
    deps.error(error);
  }
  return { success: false };
}

function reportAnalysisDiagnostics(
  analysis: ProjectReferenceAnalysis,
  deps: BicepExecutorDeps,
): boolean {
  if (analysis.errors.length > 0) {
    for (const error of analysis.errors) {
      deps.error(error);
    }
    return false;
  }
  const errorSet = new Set(analysis.errors);
  for (const diagnostic of analysis.diagnostics) {
    if (!errorSet.has(diagnostic)) {
      deps.warn(diagnostic);
    }
  }
  return true;
}

async function preflightBicep(
  operation: BicepOperation,
  context: BicepExecutorContext,
  projectRoot: string,
  deps: BicepExecutorDeps,
): Promise<boolean> {
  const versionResult = await deps.runCommand('bicep', ['--version'], { cwd: context.root });
  if (versionResult.error || versionResult.code !== 0) {
    deps.error(
      `Bicep CLI is required to ${operation} project "${projectRoot}". Install the workspace-pinned Bicep CLI (${WORKSPACE_BICEP_VERSION} or newer) and ensure "bicep" is on PATH.`,
    );
    if (versionResult.stderr.trim().length > 0) {
      deps.error(versionResult.stderr.trimEnd());
    }
    return false;
  }
  const versionCheck = checkBicepVersion(versionResult.stdout);
  if (!versionCheck.ok) {
    deps.error(versionCheck.error ?? 'Unsupported Bicep CLI version.');
    return false;
  }
  if (versionCheck.warning) {
    deps.warn(versionCheck.warning);
  }
  return true;
}

async function restoreFiles(
  files: string[],
  context: BicepExecutorContext,
  deps: BicepExecutorDeps,
): Promise<boolean> {
  for (const file of files) {
    const restoreResult = await deps.runCommand('bicep', ['restore', file], {
      cwd: context.root,
    });
    forwardOutput(restoreResult, deps);
    if (restoreResult.error || restoreResult.code !== 0) {
      deps.error(
        `Failed to restore external Bicep references for ${file}. Ensure network/registry access and that the pinned reference is available, then re-run.`,
      );
      return false;
    }
  }
  return true;
}

async function restoreExternalReferences(
  operation: BicepOperation,
  analysis: ProjectReferenceAnalysis,
  context: BicepExecutorContext,
  deps: BicepExecutorDeps,
): Promise<boolean> {
  if (operation !== 'build' && operation !== 'lint') {
    return true;
  }
  const externalFiles = [
    ...new Set(analysis.externalReferences.map((reference) => reference.file)),
  ].sort(compareStrings);
  return restoreFiles(externalFiles, context, deps);
}

function checkGoBinary(context: BicepExecutorContext, deps: BicepExecutorDeps): boolean {
  const goBinary = join(context.root, GO_BINARY_RELATIVE_PATH);
  if (deps.fileExists(goBinary)) {
    return true;
  }
  deps.error(
    `memwell-cli binary not found at ${GO_BINARY_RELATIVE_PATH}. Run "pnpm exec nx build memwell-cli" (the inferred target depends on memwell-cli:build).`,
  );
  return false;
}

function buildValidatorArgs(
  operation: BicepOperation,
  projectRoot: string,
  files: string[],
  tempDir: string | null,
): string[] {
  const args = [
    'validate',
    'bicep',
    '--root',
    projectRoot,
    '--operation',
    operation,
    '--files',
    files.join(','),
  ];
  if (tempDir) {
    args.push('--outdir', tempDir);
  }
  return args;
}

async function runGoValidator(
  operation: BicepOperation,
  context: BicepExecutorContext,
  projectRoot: string,
  files: string[],
  deps: BicepExecutorDeps,
): Promise<{ success: boolean }> {
  const tempDir = operation === 'build' ? deps.makeTempDir('nx-bicep-') : null;
  try {
    const goBinary = join(context.root, GO_BINARY_RELATIVE_PATH);
    const args = buildValidatorArgs(operation, projectRoot, files, tempDir);
    const result = await deps.runCommand(goBinary, args, {
      cwd: context.root,
      env: { ...process.env, BICEP_MODE: 'bicep' },
    });
    forwardOutput(result, deps);
    if (result.error || result.code !== 0) {
      deps.error(formatCommandFailure(operation, result));
      return { success: false };
    }
    return { success: true };
  } finally {
    if (tempDir) {
      deps.removeDir(tempDir);
    }
  }
}

export async function executeBicepTask(
  operation: BicepOperation,
  context: BicepExecutorContext,
  overrides: Partial<BicepExecutorDeps> = {},
): Promise<{ success: boolean }> {
  const deps: BicepExecutorDeps = { ...defaultDeps, ...overrides };
  const projectRoot = resolveProjectRoot(context);
  if (!projectRoot) {
    deps.error('Could not resolve the Bicep project root from the Nx executor context.');
    return { success: false };
  }

  const resolved = resolveDescriptorAndFiles(context.root, projectRoot);
  if (resolved.errors.length > 0) {
    return reportErrors(resolved.errors, deps);
  }
  if (resolved.files.length === 0) {
    deps.log(
      `No Bicep files owned by project "${context.projectName}" (${projectRoot}); nothing to ${operation}.`,
    );
    return { success: true };
  }
  if (!resolved.descriptor) {
    deps.error(`Could not resolve the Bicep project descriptor for "${projectRoot}".`);
    return { success: false };
  }

  const analysis = analyzeProjectReferences(
    context.root,
    resolved.descriptor,
    resolved.descriptors,
  );
  if (!reportAnalysisDiagnostics(analysis, deps)) {
    return { success: false };
  }
  if (!(await preflightBicep(operation, context, projectRoot, deps))) {
    return { success: false };
  }
  if (!(await restoreExternalReferences(operation, analysis, context, deps))) {
    return { success: false };
  }
  if (!checkGoBinary(context, deps)) {
    return { success: false };
  }
  return runGoValidator(operation, context, projectRoot, resolved.files, deps);
}
