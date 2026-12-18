import { checkWorkspaceAppSymlinks } from '../../helpers/web-executor.js';

export default async function checkWebDepsExecutor(_options, context) {
  return { success: checkWorkspaceAppSymlinks(context.root) };
}
