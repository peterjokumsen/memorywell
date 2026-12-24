import { existsSync, readdirSync, readFileSync } from 'node:fs';
import { join } from 'node:path';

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

function checkBffRoutes(root: string): string[] {
  const violations: string[] = [];
  const functionsDir = join(root, 'backends/bff/Functions');
  if (!existsSync(functionsDir)) {
    return violations;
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
  const violations = [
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
