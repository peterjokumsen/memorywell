import { join, relative } from 'node:path';
import { resolveProjectRoot, runWebCommand } from '../../helpers/web-executor.js';

export default async function testExecutor(options, context) {
  const nextOptions = { ...options };
  if (options?.coverage) {
    const projectRoot = resolveProjectRoot(context);
    if (projectRoot && context?.root) {
      nextOptions.runnerConfig = relative(projectRoot, join(context.root, 'vitest.apps.config.ts'));
    }
  }
  return runWebCommand('test', nextOptions, context);
}
