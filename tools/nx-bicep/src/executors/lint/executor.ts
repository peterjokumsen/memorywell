import { executeBicepTask } from '../runtime.js';

export default async function lintExecutor(_options: unknown, context: any) {
  return executeBicepTask('lint', context);
}
