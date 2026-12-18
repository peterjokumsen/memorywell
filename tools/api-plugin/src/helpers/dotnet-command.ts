import { spawn } from 'node:child_process';
import { existsSync } from 'node:fs';
import { join } from 'node:path';

const ALLOWED_DOTNET_LOCATIONS = [
  '/usr/share/dotnet/dotnet',
  '/usr/local/share/dotnet/dotnet',
  '/usr/bin/dotnet',
  '/opt/dotnet/dotnet',
];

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
    const dotnetPath = ALLOWED_DOTNET_LOCATIONS.find((location) => existsSync(location));
    if (!dotnetPath) {
      console.error(
        `dotnet executable not found in allowed locations: ${ALLOWED_DOTNET_LOCATIONS}`,
      );
      resolve({ success: false });
      return;
    }

    const child = spawn(dotnetPath, [command, ...args], {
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
