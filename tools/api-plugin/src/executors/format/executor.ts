import {
  buildCSharpierArgs,
  resolveCSharpierMode,
  resolveFormatFiles,
  type CSharpierExecutorOptions,
} from '../../helpers/csharpier.js';
import { resolveProjectRoot, runDotnetCommand } from '../../helpers/dotnet-command.js';

export default async function formatExecutor(
  options: CSharpierExecutorOptions | undefined,
  context: any,
) {
  const projectRoot = resolveProjectRoot(context);
  if (!projectRoot) {
    console.error(
      `Could not resolve the project root for "${context?.projectName ?? '<unknown>'}".`,
    );
    return { success: false };
  }

  let files: string[];
  try {
    files = resolveFormatFiles(context, projectRoot, options?.files);
  } catch (error) {
    console.error(error instanceof Error ? error.message : String(error));
    return { success: false };
  }

  if (files.length === 0) {
    console.log(`No CSharpier-owned files found for "${context.projectName}".`);
    return { success: true };
  }

  const mode = resolveCSharpierMode(options);
  const args = buildCSharpierArgs(mode, files);
  const result = await runDotnetCommand('tool', args, context.root);
  if (!result.success) {
    console.error(
      mode === 'check'
        ? 'CSharpier check failed. Restore the pinned tool with `dotnet tool restore`, then format with `pnpm exec nx run <project>:format`.'
        : 'CSharpier format failed. Restore the pinned tool with `dotnet tool restore` and retry.',
    );
    return { success: false };
  }
  return { success: true };
}
