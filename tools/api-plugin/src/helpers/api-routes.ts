import { spawnSync } from 'node:child_process';
import { existsSync } from 'node:fs';
import { delimiter, join } from 'node:path';

const KEBAB_CASE = /^[a-z][a-z0-9]*(?:-[a-z0-9]+)*$/;

export function isKebabCaseRoute(value: string): boolean {
  return KEBAB_CASE.test(value);
}

export function findApiRouteViolations(root: string): string[] {
  const validatorModule = join(root, 'backends/bff/memorywell_bff/routes.py');
  if (!existsSync(validatorModule)) {
    return ['backends/bff/memorywell_bff/routes.py: missing fail-closed Python route validator'];
  }
  const result = spawnSync(
    '/usr/bin/python3',
    ['-m', 'memorywell_bff.routes', '--root', root, '--json'],
    {
      cwd: root,
      env: {
        ...process.env,
        PYTHONPATH: [join(root, 'backends/bff'), process.env.PYTHONPATH]
          .filter(Boolean)
          .join(delimiter),
      },
      encoding: 'utf8',
    },
  );
  if (result.error) {
    return [`Python BFF route validator failed to start: ${result.error.message}`];
  }
  try {
    const parsed: unknown = JSON.parse((result.stdout ?? '').trim() || '[]');
    if (!Array.isArray(parsed) || !parsed.every((item) => typeof item === 'string')) {
      return ['Python BFF route validator returned invalid JSON'];
    }
    if (result.status !== 0 && parsed.length === 0) {
      return ['Python BFF route validator failed without diagnostics'];
    }
    return parsed;
  } catch {
    const detail = (result.stderr ?? result.stdout ?? '').trim().slice(0, 500);
    return [`Python BFF route validator failed (exit ${result.status ?? 'error'}): ${detail}`];
  }
}
