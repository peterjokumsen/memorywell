import { executeBicepTask } from '../runtime.js';

export default async function formatExecutor(_options: unknown, context: any) {
  return executeBicepTask('format', context);
}
