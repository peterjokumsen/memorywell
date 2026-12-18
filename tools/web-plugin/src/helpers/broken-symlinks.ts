import { existsSync, readdirSync, readlinkSync } from 'node:fs';
import { join, relative, sep } from 'node:path';

/**
 * Return broken symlinks under `directory` (including nested node_modules),
 * sorted for stable output.
 */
export function findBrokenSymlinks(directory) {
  const broken = [];
  if (!existsSync(directory)) {
    return broken;
  }

  scan(directory, broken);
  return broken.sort((left, right) => {
    if (left < right) {
      return -1;
    }
    if (left > right) {
      return 1;
    }
    return 0;
  });
}

function scan(directory, broken) {
  for (const entry of readdirSync(directory, { withFileTypes: true })) {
    const entryPath = join(directory, entry.name);
    if (entry.isSymbolicLink()) {
      if (!existsSync(entryPath)) {
        broken.push(entryPath);
      }
    } else if (entry.isDirectory()) {
      scan(entryPath, broken);
    }
  }
}

export function formatBrokenSymlinksMessage(brokenPaths, workspaceRoot) {
  const lines = ['Broken symlink(s) detected under apps/:'];

  for (const linkPath of brokenPaths) {
    let target;
    try {
      target = readlinkSync(linkPath);
    } catch {
      target = '<unreadable>';
    }
    const displayPath = relative(workspaceRoot, linkPath).split(sep).join('/');
    lines.push(`  - ${displayPath} -> ${target}`);
  }

  lines.push(
    '',
    'Native Federation (Sheriff) scans apps/ during Angular builds and fails on broken symlinks.',
    'If these belong to stale legacy app directories (apps/web or apps/web-angular),',
    'move any files you still need (for example .env) out and remove the stale directory.',
    'Otherwise run `pnpm install` to refresh workspace links.',
  );

  return lines.join('\n');
}
