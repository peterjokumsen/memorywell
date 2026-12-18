import { resolveProjectRoot, runDotnetCommand } from '../../helpers/dotnet-command.js';

export default async function buildExecutor(options: { configuration?: string }, context: any) {
  const projectRoot = resolveProjectRoot(context);
  if (!projectRoot) {
    console.error(
      `Could not resolve the project root for "${context?.projectName ?? '<unknown>'}".`,
    );
    return { success: false };
  }
  const args: string[] = [];
  if (options?.configuration) {
    args.push('--configuration', options.configuration);
  }
  return await runDotnetCommand('build', args, projectRoot);
}
