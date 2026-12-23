import { executeBicepTask } from '../runtime.js';

export default async function buildExecutor(_options: unknown, context: any) {
  return executeBicepTask('build', context);
}
