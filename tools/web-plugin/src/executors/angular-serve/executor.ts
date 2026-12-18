import { runWebCommand } from '../../helpers/web-executor.js';

export default async function serveExecutor(options, context) {
  return runWebCommand('serve', options, context);
}
