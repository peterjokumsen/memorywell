import { existsSync, readFileSync } from 'node:fs';
import { join, posix } from 'node:path';
import { compareStrings, findOwnedBicepFiles, normalizePosixPath } from './discovery.js';
import type { BicepProjectDescriptor } from './manifest.js';
import { parseBicepReferences, type RawBicepReference, type ReferenceKind } from './references.js';

const EXACT_SEMVER = /^\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.-]+)?$/;
const SHA256_DIGEST = /@sha256:[0-9a-fA-F]{64}$/;
const UNSUPPORTED_SCHEME = /^[A-Za-z][A-Za-z0-9+.-]*:/;

export interface ExternalReference {
  file: string;
  kind: ReferenceKind;
  specifier: string;
  referenceType: 'br' | 'ts';
  immutable: boolean;
  reason?: string;
  line: number;
}

export interface LocalReference {
  file: string;
  kind: ReferenceKind;
  specifier: string;
  resolvedPath?: string;
  ownerRoot?: string;
  exists: boolean;
  error?: string;
  line: number;
}

export interface ProjectReferenceAnalysis {
  descriptorRoot: string;
  files: string[];
  localReferences: LocalReference[];
  externalReferences: ExternalReference[];
  sharedFileInputs: string[];
  diagnostics: string[];
  errors: string[];
  cacheable: boolean;
}

export type ExternalClassification =
  | { external: false }
  | { external: true; referenceType: 'br' | 'ts'; immutable: boolean; reason?: string };

interface ReferenceOutcome {
  localReference?: LocalReference;
  externalReference?: ExternalReference;
  sharedFile?: string;
  diagnostics: string[];
  errors: string[];
  cacheable: boolean;
}

function classifyBrReference(specifier: string): ExternalClassification {
  if (SHA256_DIGEST.test(specifier)) {
    return { external: true, referenceType: 'br', immutable: true };
  }
  const withoutScheme = specifier.slice('br:'.length);
  const lastSlash = withoutScheme.lastIndexOf('/');
  const lastSegment = lastSlash === -1 ? withoutScheme : withoutScheme.slice(lastSlash + 1);
  const colonIndex = lastSegment.lastIndexOf(':');
  if (colonIndex <= 0) {
    return {
      external: true,
      referenceType: 'br',
      immutable: false,
      reason: 'missing immutable version or digest',
    };
  }
  const tag = lastSegment.slice(colonIndex + 1);
  if (EXACT_SEMVER.test(tag)) {
    return { external: true, referenceType: 'br', immutable: true };
  }
  return {
    external: true,
    referenceType: 'br',
    immutable: false,
    reason: `tag "${tag}" is not an exact semver version or digest`,
  };
}

function classifyTsReference(specifier: string): ExternalClassification {
  const withoutScheme = specifier.slice('ts:'.length);
  const colonIndex = withoutScheme.lastIndexOf(':');
  const version = colonIndex > 0 ? withoutScheme.slice(colonIndex + 1) : '';
  if (version.trim().length > 0) {
    return { external: true, referenceType: 'ts', immutable: true };
  }
  return {
    external: true,
    referenceType: 'ts',
    immutable: false,
    reason: 'missing template spec version',
  };
}

export function classifyExternalReference(specifier: string): ExternalClassification {
  if (specifier.startsWith('br:')) {
    return classifyBrReference(specifier);
  }
  if (specifier.startsWith('ts:')) {
    return classifyTsReference(specifier);
  }
  return { external: false };
}

function resolveLocalSpecifier(
  file: string,
  specifier: string,
): { resolvedPath?: string; error?: string } {
  if (specifier.includes('\\')) {
    return { error: `unsupported backslash path "${specifier}"` };
  }
  if (specifier.startsWith('/')) {
    return { error: `absolute path "${specifier}" is not supported` };
  }
  const fromDirectory = posix.dirname(file);
  const joined = posix.normalize(posix.join(fromDirectory === '.' ? '' : fromDirectory, specifier));
  if (joined === '..' || joined.startsWith('../') || joined.startsWith('/')) {
    return { error: `path "${specifier}" escapes the workspace root` };
  }
  return { resolvedPath: normalizePosixPath(joined) };
}

function findOwningRoot(workspacePath: string, roots: string[]): string | undefined {
  let owner: string | undefined;
  for (const root of roots) {
    if (root === '.') {
      owner ??= root;
      continue;
    }
    if (workspacePath === root || workspacePath.startsWith(`${root}/`)) {
      if (!owner || root.length > owner.length || owner === '.') {
        owner = root;
      }
    }
  }
  return owner;
}

function describeLocation(file: string, line: number): string {
  return `${file}:${line}`;
}

function diagnosticOutcome(
  message: string,
  isError: boolean,
  localReference?: LocalReference,
): ReferenceOutcome {
  return {
    localReference,
    diagnostics: [message],
    errors: isError ? [message] : [],
    cacheable: false,
  };
}

function analyzeDynamicReference(
  file: string,
  reference: RawBicepReference,
  projectName: string,
): ReferenceOutcome {
  const detail =
    reference.specifier.length > 0
      ? `interpolated ${reference.kind} reference "${reference.specifier}" cannot be resolved statically`
      : `${reference.kind} reference path is not a string literal and cannot be resolved statically`;
  return diagnosticOutcome(
    `${describeLocation(file, reference.line)}: ${detail}; caching disabled for project "${projectName}".`,
    false,
  );
}

function analyzeExternalReference(
  file: string,
  reference: RawBicepReference,
  classified: Extract<ExternalClassification, { external: true }>,
  projectName: string,
): ReferenceOutcome {
  const externalReference: ExternalReference = {
    file,
    kind: reference.kind,
    specifier: reference.specifier,
    referenceType: classified.referenceType,
    immutable: classified.immutable,
    reason: classified.reason,
    line: reference.line,
  };
  if (classified.immutable) {
    return {
      externalReference,
      diagnostics: [],
      errors: [],
      cacheable: true,
    };
  }
  const reason = classified.reason ?? 'mutable external reference';
  const message = `${describeLocation(file, reference.line)}: external ${classified.referenceType} reference "${reference.specifier}" is not immutable (${reason}); caching disabled for project "${projectName}".`;
  return {
    ...diagnosticOutcome(message, false),
    externalReference,
  };
}

function analyzeLocalReference(
  workspaceRoot: string,
  file: string,
  reference: RawBicepReference,
  projectName: string,
  allRoots: string[],
): ReferenceOutcome {
  const location = describeLocation(file, reference.line);
  if (UNSUPPORTED_SCHEME.test(reference.specifier)) {
    return diagnosticOutcome(
      `${location}: unsupported reference scheme in "${reference.specifier}".`,
      true,
    );
  }
  const resolution = resolveLocalSpecifier(file, reference.specifier);
  if (!resolution.resolvedPath) {
    const message = `${location}: unresolved ${reference.kind} reference "${reference.specifier}" (${resolution.error}); caching disabled for project "${projectName}".`;
    return diagnosticOutcome(message, true, {
      file,
      kind: reference.kind,
      specifier: reference.specifier,
      exists: false,
      error: resolution.error,
      line: reference.line,
    });
  }
  const exists = existsSync(join(workspaceRoot, resolution.resolvedPath));
  if (!exists) {
    const message = `${location}: unresolved local ${reference.kind} reference "${reference.specifier}" -> "${resolution.resolvedPath}" not found; caching disabled for project "${projectName}".`;
    return diagnosticOutcome(message, true, {
      file,
      kind: reference.kind,
      specifier: reference.specifier,
      resolvedPath: resolution.resolvedPath,
      exists: false,
      error: 'file not found',
      line: reference.line,
    });
  }
  const ownerRoot = findOwningRoot(resolution.resolvedPath, allRoots);
  return {
    localReference: {
      file,
      kind: reference.kind,
      specifier: reference.specifier,
      resolvedPath: resolution.resolvedPath,
      ownerRoot,
      exists: true,
      line: reference.line,
    },
    sharedFile: ownerRoot ? undefined : resolution.resolvedPath,
    diagnostics: [],
    errors: [],
    cacheable: true,
  };
}

function analyzeReference(
  workspaceRoot: string,
  file: string,
  reference: RawBicepReference,
  projectName: string,
  allRoots: string[],
): ReferenceOutcome {
  if (!reference.literal) {
    return analyzeDynamicReference(file, reference, projectName);
  }
  const external = classifyExternalReference(reference.specifier);
  if (external.external) {
    return analyzeExternalReference(file, reference, external, projectName);
  }
  return analyzeLocalReference(workspaceRoot, file, reference, projectName, allRoots);
}

interface AccumulatedReferences {
  localReferences: LocalReference[];
  externalReferences: ExternalReference[];
  sharedFileInputs: Set<string>;
  diagnostics: string[];
  errors: string[];
  cacheable: boolean;
}

function mergeOutcome(accumulator: AccumulatedReferences, outcome: ReferenceOutcome): void {
  if (outcome.localReference) {
    accumulator.localReferences.push(outcome.localReference);
  }
  if (outcome.externalReference) {
    accumulator.externalReferences.push(outcome.externalReference);
  }
  if (outcome.sharedFile) {
    accumulator.sharedFileInputs.add(outcome.sharedFile);
  }
  accumulator.diagnostics.push(...outcome.diagnostics);
  accumulator.errors.push(...outcome.errors);
  accumulator.cacheable = accumulator.cacheable && outcome.cacheable;
}

function ownedWorkspaceFiles(
  workspaceRoot: string,
  descriptor: BicepProjectDescriptor,
  allDescriptors: BicepProjectDescriptor[],
): string[] {
  const allRoots = allDescriptors.map((item) => item.root);
  const owned = findOwnedBicepFiles(workspaceRoot, descriptor, allRoots);
  return owned.map((file) => (descriptor.root === '.' ? file : `${descriptor.root}/${file}`));
}

function readFileSource(workspaceRoot: string, file: string): { source?: string; error?: string } {
  try {
    return { source: readFileSync(join(workspaceRoot, file), 'utf8') };
  } catch (error) {
    return { error: error instanceof Error ? error.message : String(error) };
  }
}

function analyzeFile(
  workspaceRoot: string,
  file: string,
  descriptor: BicepProjectDescriptor,
  allRoots: string[],
  accumulator: AccumulatedReferences,
): void {
  const read = readFileSource(workspaceRoot, file);
  if (read.error !== undefined) {
    const message = `${file}: unable to read source (${read.error}).`;
    accumulator.diagnostics.push(message);
    accumulator.errors.push(message);
    accumulator.cacheable = false;
    return;
  }
  for (const reference of parseBicepReferences(read.source ?? '')) {
    mergeOutcome(
      accumulator,
      analyzeReference(workspaceRoot, file, reference, descriptor.name, allRoots),
    );
  }
}

export function analyzeProjectReferences(
  workspaceRoot: string,
  descriptor: BicepProjectDescriptor,
  allDescriptors: BicepProjectDescriptor[],
): ProjectReferenceAnalysis {
  const files = ownedWorkspaceFiles(workspaceRoot, descriptor, allDescriptors);
  const allRoots = allDescriptors.map((item) => item.root);
  const accumulator: AccumulatedReferences = {
    localReferences: [],
    externalReferences: [],
    sharedFileInputs: new Set(),
    diagnostics: [],
    errors: [],
    cacheable: true,
  };
  for (const file of files) {
    analyzeFile(workspaceRoot, file, descriptor, allRoots, accumulator);
  }
  accumulator.localReferences.sort(
    (left, right) => left.file.localeCompare(right.file) || left.line - right.line,
  );
  accumulator.externalReferences.sort(
    (left, right) => left.file.localeCompare(right.file) || left.line - right.line,
  );
  accumulator.diagnostics.sort(compareStrings);
  accumulator.errors.sort(compareStrings);
  return {
    descriptorRoot: descriptor.root,
    files,
    localReferences: accumulator.localReferences,
    externalReferences: accumulator.externalReferences,
    sharedFileInputs: [...accumulator.sharedFileInputs].sort(compareStrings),
    diagnostics: accumulator.diagnostics,
    errors: accumulator.errors,
    cacheable: accumulator.cacheable,
  };
}

export function projectRootOfPath(workspacePath: string, roots: string[]): string | undefined {
  return findOwningRoot(workspacePath, roots);
}
