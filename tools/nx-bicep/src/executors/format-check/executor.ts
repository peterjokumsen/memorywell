import { executeBicepTask } from '../runtime.js';

export default async function formatCheckExecutor(_options: unknown, context: any) {
  return executeBicepTask('format-check', context);
}
