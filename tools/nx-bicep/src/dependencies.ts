import { analyzeProjectReferences } from './analysis.js';
import {
  compareStrings,
  discoverBicepProjectDescriptors,
  normalizePosixPath,
} from './discovery.js';

export interface RawProjectDependency {
  source: string;
  target: string;
  type: 'static';
  sourceFile: string;
}

export interface CreateDependenciesContextLike {
  workspaceRoot: string;
  projects: Record<string, { root?: string; tags?: string[] }>;
}

function isBicepProject(project: { root?: string; tags?: string[] }): boolean {
  return (project.tags ?? []).includes('platform:bicep') && Boolean(project.root);
}

function collectManifestPaths(context: CreateDependenciesContextLike): string[] {
  return Object.values(context.projects)
    .filter(isBicepProject)
    .map((project) => {
      const root = normalizePosixPath(project.root as string);
      return root === '.' ? 'bicep.project.json' : `${root}/bicep.project.json`;
    })
    .sort(compareStrings);
}

function buildRootToProjectMap(context: CreateDependenciesContextLike): Map<string, string> {
  const rootToProject = new Map<string, string>();
  for (const [projectName, project] of Object.entries(context.projects)) {
    if (isBicepProject(project)) {
      rootToProject.set(normalizePosixPath(project.root as string), projectName);
    }
  }
  return rootToProject;
}

interface DependencyCandidate {
  target: string;
  sourceFile: string;
}

function collectTargetDependencies(
  sourceRoot: string,
  references: ReturnType<typeof analyzeProjectReferences>['localReferences'],
  rootToProject: Map<string, string>,
): Map<string, DependencyCandidate> {
  const candidates = new Map<string, DependencyCandidate>();
  for (const reference of references) {
    if (!reference.exists || !reference.ownerRoot || reference.ownerRoot === sourceRoot) {
      continue;
    }
    const target = rootToProject.get(reference.ownerRoot);
    if (!target) {
      continue;
    }
    const existing = candidates.get(target);
    if (!existing || reference.file.localeCompare(existing.sourceFile) < 0) {
      candidates.set(target, { target, sourceFile: reference.file });
    }
  }
  return candidates;
}

function addDescriptorDependencies(
  workspaceRoot: string,
  descriptor: ReturnType<typeof discoverBicepProjectDescriptors>['descriptors'][number],
  allDescriptors: ReturnType<typeof discoverBicepProjectDescriptors>['descriptors'],
  rootToProject: Map<string, string>,
  dependencyMap: Map<string, RawProjectDependency>,
): void {
  const sourceName = rootToProject.get(descriptor.root) ?? descriptor.name;
  const analysis = analyzeProjectReferences(workspaceRoot, descriptor, allDescriptors);
  const candidates = collectTargetDependencies(
    descriptor.root,
    analysis.localReferences,
    rootToProject,
  );
  for (const [targetName, candidate] of candidates) {
    if (targetName === sourceName) {
      continue;
    }
    dependencyMap.set(`${sourceName}->${targetName}`, {
      source: sourceName,
      target: targetName,
      type: 'static',
      sourceFile: candidate.sourceFile,
    });
  }
}

export function createDependencies(
  _options: unknown,
  context: CreateDependenciesContextLike,
): RawProjectDependency[] {
  const manifestPaths = collectManifestPaths(context);
  if (manifestPaths.length === 0) {
    return [];
  }
  const { descriptors, errors } = discoverBicepProjectDescriptors(
    context.workspaceRoot,
    manifestPaths,
  );
  if (errors.length > 0) {
    throw new Error(`nx-bicep dependency discovery failed:\n${errors.join('\n')}`);
  }
  const rootToProject = buildRootToProjectMap(context);
  for (const descriptor of descriptors) {
    if (!rootToProject.has(descriptor.root)) {
      rootToProject.set(descriptor.root, descriptor.name);
    }
  }
  const dependencyMap = new Map<string, RawProjectDependency>();
  for (const descriptor of descriptors) {
    addDescriptorDependencies(
      context.workspaceRoot,
      descriptor,
      descriptors,
      rootToProject,
      dependencyMap,
    );
  }
  return [...dependencyMap.values()].sort(
    (left, right) =>
      left.source.localeCompare(right.source) || left.target.localeCompare(right.target),
  );
}
