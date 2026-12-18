import { spawn } from 'node:child_process';
import { join } from 'node:path';

export function resolveProjectRoot(context: any): string | null {
  if (!context?.projectName) {
    return null;
  }
  const project = context.projectsConfigurations?.projects?.[context.projectName];
  if (!project?.root) {
    return null;
  }
  return join(context.root, project.root);
}

export function runDotnetCommand(
  command: string,
  args: string[],
  cwd: string,
): Promise<{ success: boolean }> {
  return new Promise((resolve) => {
    const child = spawn('dotnet', [command, ...args], {
      // NOSONAR
      cwd,
      stdio: 'inherit',
    });

    child.once('error', (error: Error) => {
      console.error(`Failed to start dotnet: ${error.message}`);
      resolve({ success: false });
    });
    child.once('close', (code: number | null) => {
      resolve({ success: code === 0 });
    });
  });
}
