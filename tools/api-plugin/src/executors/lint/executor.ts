import { findApiRouteViolations } from '../../helpers/api-routes.js';
import { resolveProjectRoot, runDotnetCommand } from '../../helpers/dotnet-command.js';

export default async function lintExecutor(_options: unknown, context: any) {
  const projectRoot = resolveProjectRoot(context);
  if (!projectRoot) {
    console.error(
      `Could not resolve the project root for "${context?.projectName ?? '<unknown>'}".`,
    );
    return { success: false };
  }
  const formatResult = await runDotnetCommand('format', ['--verify-no-changes'], projectRoot);
  if (!formatResult.success) {
    return { success: false };
  }
  const violations = await Promise.resolve(findApiRouteViolations(context.root));
  if (violations.length > 0) {
    console.error('Non-REST/kebab-case API route(s) detected:');
    for (const violation of violations) {
      console.error(`  - ${violation}`);
    }
    return { success: false };
  }
  return { success: true };
}
