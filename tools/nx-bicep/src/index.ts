import {
  compareStrings,
  createProjectConfiguration,
  discoverBicepProjectDescriptors,
  normalizePosixPath,
} from './discovery.js';

export interface NxBicepPluginOptions {
  /** Optional deny-list of manifest file paths relative to the workspace root. */
  exclude?: string[];
}

export const name = '@memorywell/nx-bicep';

export const createNodes = [
  '**/bicep.project.json',
  (
    manifestFiles: readonly string[],
    options: NxBicepPluginOptions | undefined,
    context: { workspaceRoot: string; nxJsonConfiguration: unknown },
  ): Array<readonly [string, { projects: Record<string, Record<string, unknown>> }]> => {
    const excluded = new Set((options?.exclude ?? []).map((path) => normalizePosixPath(path)));
    const selected = manifestFiles
      .map((file) => normalizePosixPath(file))
      .filter((file) => !excluded.has(file))
      .sort(compareStrings);
    const { descriptors, errors } = discoverBicepProjectDescriptors(
      context.workspaceRoot,
      selected,
    );
    if (errors.length > 0) {
      throw new Error(`nx-bicep project discovery failed:\n${errors.join('\n')}`);
    }
    return descriptors.map((descriptor) => [
      descriptor.manifestPath,
      {
        projects: {
          [descriptor.root]: createProjectConfiguration(descriptor),
        },
      },
    ]);
  },
] as const;

export {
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
