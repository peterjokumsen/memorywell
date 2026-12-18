import { resolveProjectRoot, runDotnetCommand } from '../../helpers/dotnet-command.js';

export default async function testExecutor(
  options: { configuration?: string; collect?: string; [key: string]: unknown },
  context: any,
) {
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
  if (options?.collect) {
    args.push('--collect', options.collect);
  }
  for (const [key, value] of Object.entries(options ?? {})) {
    if (key === 'configuration' || key === 'collect') {
      continue;
    }
    args.push(`--${key}`);
    if (typeof value === 'string' && value !== '') {
      args.push(value);
    } else if (typeof value === 'number' || typeof value === 'boolean') {
      args.push(String(value));
    }
  }
  return await runDotnetCommand('test', args, projectRoot);
}
