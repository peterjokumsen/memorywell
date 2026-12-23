import { analyzeProjectReferences, type ProjectReferenceAnalysis } from './analysis.js';
import { createDependencies } from './dependencies.js';
import {
  compareStrings,
  createProjectConfiguration,
  discoverBicepProjectDescriptors,
  normalizePosixPath,
} from './discovery.js';
import type { BicepProjectDescriptor } from './manifest.js';

export interface NxBicepPluginOptions {
  /** Optional deny-list of manifest file paths relative to the workspace root. */
  exclude?: string[];
}

export const name = '@memorywell/nx-bicep';

function buildDependencyEdges(analyses: ProjectReferenceAnalysis[]): Map<string, Set<string>> {
  const roots = new Set(analyses.map((analysis) => analysis.descriptorRoot));
  const edges = new Map<string, Set<string>>();
  for (const analysis of analyses) {
    const targets = new Set<string>();
    for (const reference of analysis.localReferences) {
      if (isProjectReference(reference, analysis.descriptorRoot, roots)) {
        targets.add(reference.ownerRoot as string);
      }
    }
    edges.set(analysis.descriptorRoot, targets);
  }
  return edges;
}

function isProjectReference(
  reference: ProjectReferenceAnalysis['localReferences'][number],
  sourceRoot: string,
  roots: Set<string>,
): boolean {
  return Boolean(
    reference.exists &&
    reference.ownerRoot &&
    reference.ownerRoot !== sourceRoot &&
    roots.has(reference.ownerRoot),
  );
}

function propagateUncacheable(
  analyses: ProjectReferenceAnalysis[],
  edges: Map<string, Set<string>>,
): Set<string> {
  const uncacheable = new Set(
    analyses.filter((analysis) => !analysis.cacheable).map((analysis) => analysis.descriptorRoot),
  );
  let changed = true;
  while (changed) {
    changed = false;
    for (const [source, targets] of edges) {
      if (uncacheable.has(source)) {
        continue;
      }
      if ([...targets].some((target) => uncacheable.has(target))) {
        uncacheable.add(source);
        changed = true;
      }
    }
  }
  return uncacheable;
}

function collectReachableSharedInputs(
  root: string,
  edges: Map<string, Set<string>>,
  analysisByRoot: Map<string, ProjectReferenceAnalysis>,
): string[] {
  const visited = new Set<string>();
  const queue = [root];
  const shared = new Set<string>();
  for (let index = 0; index < queue.length; index += 1) {
    const current = queue[index];
    if (visited.has(current)) {
      continue;
    }
    visited.add(current);
    for (const file of analysisByRoot.get(current)?.sharedFileInputs ?? []) {
      shared.add(file);
    }
    for (const target of edges.get(current) ?? []) {
      if (!visited.has(target)) {
        queue.push(target);
      }
    }
  }
  return [...shared].sort(compareStrings);
}

function analyzeDescriptors(
  workspaceRoot: string,
  descriptors: BicepProjectDescriptor[],
): ProjectReferenceAnalysis[] {
  return descriptors.map((descriptor) =>
    analyzeProjectReferences(workspaceRoot, descriptor, descriptors),
  );
}

export const BICEP_PLUGIN_FILES_GLOB = '**/{bicep.project.json,*.bicep,*.bicepparam}';

function isManifestPath(filePath: string): boolean {
  const normalized = normalizePosixPath(filePath);
  return normalized === 'bicep.project.json' || normalized.endsWith('/bicep.project.json');
}

function selectManifestFiles(
  matchedFiles: readonly string[],
  options: NxBicepPluginOptions | undefined,
): { normalizedFiles: string[]; manifestFiles: string[] } {
  const excluded = new Set((options?.exclude ?? []).map((path) => normalizePosixPath(path)));
  const normalizedFiles = [...new Set(matchedFiles.map((file) => normalizePosixPath(file)))].sort(
    compareStrings,
  );
  const manifestFiles = normalizedFiles.filter(
    (file) => isManifestPath(file) && !excluded.has(file),
  );
  return { normalizedFiles, manifestFiles };
}

function logAnalysisDiagnostics(analyses: ProjectReferenceAnalysis[]): void {
  for (const analysis of analyses) {
    for (const diagnostic of analysis.diagnostics) {
      console.warn(`nx-bicep: ${diagnostic}`);
    }
  }
}

function buildProjectResults(
  descriptors: BicepProjectDescriptor[],
  analyses: ProjectReferenceAnalysis[],
  edges: Map<string, Set<string>>,
  uncacheable: Set<string>,
): Map<string, { projects?: Record<string, Record<string, unknown>> }> {
  const analysisByRoot = new Map(analyses.map((analysis) => [analysis.descriptorRoot, analysis]));
  const results = new Map<string, { projects?: Record<string, Record<string, unknown>> }>();
  for (const descriptor of descriptors) {
    const analysis = analysisByRoot.get(descriptor.root);
    results.set(descriptor.manifestPath, {
      projects: {
        [descriptor.root]: createProjectConfiguration(descriptor, {
          sharedFileInputs: collectReachableSharedInputs(descriptor.root, edges, analysisByRoot),
          cacheable: !uncacheable.has(descriptor.root),
          diagnostics: analysis?.diagnostics ?? [],
        }),
      },
    });
  }
  return results;
}

export const createNodes = [
  BICEP_PLUGIN_FILES_GLOB,
  (
    matchedFiles: readonly string[],
    options: NxBicepPluginOptions | undefined,
    context: { workspaceRoot: string; nxJsonConfiguration: unknown },
  ): Array<readonly [string, { projects?: Record<string, Record<string, unknown>> }]> => {
    const { normalizedFiles, manifestFiles } = selectManifestFiles(matchedFiles, options);
    const { descriptors, errors } = discoverBicepProjectDescriptors(
      context.workspaceRoot,
      manifestFiles,
    );
    if (errors.length > 0) {
      throw new Error(`nx-bicep project discovery failed:\n${errors.join('\n')}`);
    }
    const analyses = analyzeDescriptors(context.workspaceRoot, descriptors);
    const edges = buildDependencyEdges(analyses);
    const uncacheable = propagateUncacheable(analyses, edges);
    logAnalysisDiagnostics(analyses);
    const results = buildProjectResults(descriptors, analyses, edges, uncacheable);
    return normalizedFiles.map((file) => [file, results.get(file) ?? {}]);
  },
] as const;

export { createDependencies };

export { analyzeProjectReferences, classifyExternalReference } from './analysis.js';
export {
  bicepConfigInputPatterns,
  compareStrings,
  createBicepTargetInputs,
  createProjectConfiguration,
  DEFAULT_EXCLUDED_DIRS,
  DEFAULT_INCLUDE_GLOBS,
  discoverBicepProjectDescriptors,
  findOwnedBicepFiles,
  findProjectManifestPaths,
  hasExplicitNxProjectConfig,
} from './discovery.js';
export { globToRegExp, matchesAnyGlob, matchesGlob, validateGlob } from './glob.js';
export {
  BICEP_PLATFORM_TAG,
  isNestedProjectRoot,
  MANIFEST_FILENAME,
  parseManifestContent,
} from './manifest.js';
export type { BicepProjectDescriptor, BicepProjectManifest } from './manifest.js';
export { parseBicepReferences } from './references.js';
