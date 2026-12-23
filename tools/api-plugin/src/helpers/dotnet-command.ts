import { spawn } from 'node:child_process';
import { existsSync } from 'node:fs';
import { join } from 'node:path';

const ALLOWED_DOTNET_LOCATIONS = [
  '/usr/share/dotnet/dotnet',
  '/usr/local/share/dotnet/dotnet',
  '/usr/bin/dotnet',
  '/opt/dotnet/dotnet',
];

export function dotnetLocations(): string[] {
  return [process.env.DOTNET_ROOT, process.env.DOTNET_ROOT_X64]
    .filter((root): root is string => Boolean(root))
    .map((root) => join(root, 'dotnet'))
    .concat(ALLOWED_DOTNET_LOCATIONS);
}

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
    const locations = dotnetLocations();
    const dotnetPath = locations.find((location) => existsSync(location));
    if (!dotnetPath) {
      console.error(`dotnet executable not found in allowed locations: ${locations.join(', ')}`);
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
