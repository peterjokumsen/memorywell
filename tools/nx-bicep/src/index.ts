import { createProjectConfiguration, discoverBicepProjectDescriptors } from './discovery.js';

export interface NxBicepPluginOptions {
  /** Optional deny-list of manifest file paths relative to the workspace root. */
  exclude?: string[];
}

export const name = '@memorywell/nx-bicep';

export const createNodes = [
  '**/bicep.project.json',
  async (
    manifestFiles: readonly string[],
    options: NxBicepPluginOptions | undefined,
    context: { workspaceRoot: string; nxJsonConfiguration: unknown },
  ): Promise<Array<readonly [string, { projects: Record<string, Record<string, unknown>> }]>> => {
    const excluded = new Set((options?.exclude ?? []).map((path) => path.replace(/^\.\//, '')));
    const selected = manifestFiles.filter((file) => !excluded.has(file.replace(/^\.\//, '')));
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
  createProjectConfiguration,
  DEFAULT_EXCLUDED_DIRS,
  DEFAULT_INCLUDE_GLOBS,
  discoverBicepProjectDescriptors,
  findOwnedBicepFiles,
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
