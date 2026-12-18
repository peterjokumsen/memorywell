import { spawn } from 'node:child_process';
import { existsSync } from 'node:fs';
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
    const dotnetArgs = [command, ...args];
    let child: ReturnType<typeof spawn> | undefined;

    if (existsSync('/usr/share/dotnet/dotnet')) {
      child = spawn('/usr/share/dotnet/dotnet', dotnetArgs, {
        cwd,
        stdio: 'inherit',
      });
    } else if (existsSync('/usr/local/share/dotnet/dotnet')) {
      child = spawn('/usr/local/share/dotnet/dotnet', dotnetArgs, {
        cwd,
        stdio: 'inherit',
      });
    } else if (existsSync('/usr/bin/dotnet')) {
      child = spawn('/usr/bin/dotnet', dotnetArgs, {
        cwd,
        stdio: 'inherit',
      });
    } else if (existsSync('/opt/dotnet/dotnet')) {
      child = spawn('/opt/dotnet/dotnet', dotnetArgs, {
        cwd,
        stdio: 'inherit',
      });
    } else {
      console.error('dotnet executable not found in a trusted absolute location.');
      resolve({ success: false });
      return;
    }

    child.once('error', (error: Error) => {
      console.error(`Failed to start dotnet: ${error.message}`);
      resolve({ success: false });
    });
    child.once('close', (code: number | null) => {
      resolve({ success: code === 0 });
    });
  });
}
