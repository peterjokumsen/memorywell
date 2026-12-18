import { findApiRouteViolations } from '../../helpers/api-routes.js';

export default async function checkApiRoutesExecutor(_options, context) {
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
