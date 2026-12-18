import { runWebCommand } from '../../helpers/web-executor.js';

export default async function buildExecutor(options, context) {
  return runWebCommand('build', options, context);
}
