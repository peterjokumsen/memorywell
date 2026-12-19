import { spawn } from 'node:child_process';
import { createRequire } from 'node:module';
import { join } from 'node:path';

export function buildAngularArgs(command, options) {
  const args = [command];
  if (options.configuration) {
    args.push('--configuration', options.configuration);
  }
  if (command === 'serve' && options.port !== undefined) {
    args.push('--port', String(options.port));
  }
  if (command === 'test') {
    args.push(`--watch=${options.watch === true}`);
    if (options.coverage) {
      args.push('--coverage', '--coverage-reporters=lcov', '--coverage-reporters=json-summary');
    }
    if (options.runnerConfig) {
      args.push(`--runner-config=${options.runnerConfig}`);
    }
  }
  return args;
}

function resolveAngularCli(workspaceRoot) {
  const workspaceRequire = createRequire(join(workspaceRoot, 'package.json'));
  return workspaceRequire.resolve('@angular/cli/bin/ng.js');
}

export function runAngularCommand(workspaceRoot, projectRoot, command, options) {
  const ngCli = resolveAngularCli(workspaceRoot);
  const args = [ngCli, ...buildAngularArgs(command, options)];

  return new Promise((resolve) => {
    const child = spawn(process.execPath, args, {
      cwd: projectRoot,
      stdio: 'inherit',
    });

    const forwardSigint = () => child.kill('SIGINT');
    const forwardSigterm = () => child.kill('SIGTERM');
    const cleanup = () => {
      process.off('SIGINT', forwardSigint);
      process.off('SIGTERM', forwardSigterm);
    };

    process.once('SIGINT', forwardSigint);
    process.once('SIGTERM', forwardSigterm);

    child.once('error', (error) => {
      cleanup();
      console.error(`Failed to start Angular CLI: ${error.message}`);
      resolve({ success: false });
    });
    child.once('close', (code) => {
      cleanup();
      resolve({ success: code === 0 });
    });
  });
}
