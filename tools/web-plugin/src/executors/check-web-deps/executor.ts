import { checkWorkspaceAppSymlinks } from '../../helpers/web-executor.js';

export default async function checkWebDepsExecutor(_options, context) {
  const success = await Promise.resolve(checkWorkspaceAppSymlinks(context.root));
  return { success };
}
