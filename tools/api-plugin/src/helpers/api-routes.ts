import { spawnSync } from 'node:child_process';
import { existsSync, readdirSync, readFileSync } from 'node:fs';
import { delimiter, join } from 'node:path';

const KEBAB_CASE = /^[a-z][a-z0-9]*(?:-[a-z0-9]+)*$/;

export function isKebabCaseRoute(value: string): boolean {
  return KEBAB_CASE.test(value);
}

function extractBracketBlock(
  content: string,
  startMarker: string,
  endMarker: string,
): string | null {
  const start = content.indexOf(startMarker);
  if (start < 0) {
    return null;
  }
  const open = content.indexOf('[', start);
  if (open < 0) {
    return null;
  }
  const close = content.indexOf(endMarker, open);
  if (close < 0) {
    return null;
  }
  return content.slice(open, close + endMarker.length);
}

function collectQuotedStrings(block: string): string[] {
  const values: string[] = [];
  const regex = /"([^"]+)"/g;
  let match: RegExpExecArray | null;
  while ((match = regex.exec(block)) !== null) {
    values.push(match[1]);
  }
  return values;
}

function checkPythonRoutes(root: string): string[] | null {
  const validatorModule = join(root, 'backends/bff/memorywell_bff/routes.py');
  if (!existsSync(validatorModule)) {
    return null;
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

function checkBffRoutes(root: string): string[] {
  const violations: string[] = [];
  const functionsDir = join(root, 'backends/bff/Functions');
  if (!existsSync(functionsDir)) {
    return ['backends/bff/Functions: route source directory is missing'];
  }
  for (const file of readdirSync(functionsDir)
    .filter((name) => name.endsWith('.cs'))
    .sort((left, right) => left.localeCompare(right))) {
    const relative = `backends/bff/Functions/${file}`;
    const content = readFileSync(join(functionsDir, file), 'utf8');
    const routeRegex = /Route\s*=\s*"([^"]+)"/g;
    let match: RegExpExecArray | null;
    while ((match = routeRegex.exec(content)) !== null) {
      const route = match[1];
      if (route === 'openapi.json') {
        continue;
      }
      const staticSegments = route
        .split('/')
        .filter((segment) => segment.length > 0 && !segment.startsWith('{'));
      if (staticSegments.length === 0 || !staticSegments.every(isKebabCaseRoute)) {
        violations.push(`${relative}: Route "${route}" is not kebab-case`);
      }
    }
  }
  return violations;
}

function checkClientEntities(root: string): string[] {
  const violations: string[] = [];
  const clientFile = join(root, 'libs/ts-lib-api-client/src/bff-client.ts');
  if (!existsSync(clientFile)) {
    return violations;
  }
  const content = readFileSync(clientFile, 'utf8');
  const block = extractBracketBlock(content, 'BFF_ENTITIES', 'as const;');
  if (!block) {
    return violations;
  }
  for (const value of collectQuotedStrings(block)) {
    if (!isKebabCaseRoute(value)) {
      violations.push(
        `libs/ts-lib-api-client/src/bff-client.ts: entity "${value}" is not kebab-case`,
      );
    }
  }
  return violations;
}

function checkOpenApiPaths(root: string): string[] {
  const violations: string[] = [];
  const openApiFile = join(root, 'backends/bff/openapi.json');
  if (!existsSync(openApiFile)) {
    return violations;
  }
  let parsed: { paths?: Record<string, unknown> };
  try {
    parsed = JSON.parse(readFileSync(openApiFile, 'utf8')) as { paths?: Record<string, unknown> };
  } catch {
    return ['backends/bff/openapi.json: unable to parse OpenAPI JSON'];
  }
  const paths = parsed.paths ?? {};
  for (const pathKey of Object.keys(paths)) {
    const segments = pathKey.split('/').filter(Boolean);
    const entitySegment = (segments[1] ?? segments[0] ?? '').split('{')[0].replace(/\/$/, '');
    if (entitySegment !== '' && !isKebabCaseRoute(entitySegment)) {
      violations.push(`backends/bff/openapi.json: path "${pathKey}" is not kebab-case`);
    }
  }
  return violations;
}

export function findApiRouteViolations(root: string): string[] {
  const pythonViolations = checkPythonRoutes(root);
  const violations = pythonViolations ?? [
    ...checkBffRoutes(root),
    ...checkClientEntities(root),
    ...checkOpenApiPaths(root),
  ];

  return violations.sort((left, right) => {
    if (left < right) {
      return -1;
    }
    if (left > right) {
      return 1;
    }
    return 0;
  });
}
