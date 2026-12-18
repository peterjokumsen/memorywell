import { join } from 'node:path';
import { runAngularCommand } from './angular-command.js';
import { findBrokenSymlinks, formatBrokenSymlinksMessage } from './broken-symlinks.js';

export function resolveProjectRoot(context) {
  if (!context.projectName) {
    return null;
  }
  const project = context.projectsConfigurations?.projects?.[context.projectName];
  if (!project?.root) {
    return null;
  }
  return join(context.root, project.root);
}

export function checkWorkspaceAppSymlinks(workspaceRoot) {
  const broken = findBrokenSymlinks(join(workspaceRoot, 'apps'));
  if (broken.length === 0) {
    return true;
  }
  console.error(formatBrokenSymlinksMessage(broken, workspaceRoot));
  return false;
}

export async function runWebCommand(command, options, context) {
  const projectRoot = resolveProjectRoot(context);
  if (!projectRoot) {
    console.error(
      `Could not resolve the project root for "${context.projectName ?? '<unknown>'}".`,
    );
    return { success: false };
  }

  try {
    if (!checkWorkspaceAppSymlinks(context.root)) {
      return { success: false };
    }
    return await runAngularCommand(context.root, projectRoot, command, options);
  } catch (error) {
    console.error(error instanceof Error ? error.message : String(error));
    return { success: false };
  }
}
