import { existsSync, readFileSync } from 'node:fs';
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

export function findApiRouteViolations(root: string): string[] {
  const violations: string[] = [];

  const bffFile = join(root, 'bffs/web-bff/Functions/BffFunctions.cs');
  if (existsSync(bffFile)) {
    const content = readFileSync(bffFile, 'utf8');
    const routeRegex = /Route\s*=\s*"([^"]+)"/g;
    let match: RegExpExecArray | null;
    while ((match = routeRegex.exec(content)) !== null) {
      const route = match[1];
      const pathPart = route.replace(/\/\{[^}]*\}/g, '');
      if (!isKebabCaseRoute(pathPart)) {
        violations.push(
          `bffs/web-bff/Functions/BffFunctions.cs: Route "${route}" is not kebab-case`,
        );
      }
    }
  }

  const proxyFile = join(root, 'backends/api/Endpoints/ProxyEndpoints.cs');
  if (existsSync(proxyFile)) {
    const content = readFileSync(proxyFile, 'utf8');
    const block = extractBracketBlock(content, 'Entities', '];');
    if (block) {
      for (const value of collectQuotedStrings(block)) {
        if (!isKebabCaseRoute(value)) {
          violations.push(
            `backends/api/Endpoints/ProxyEndpoints.cs: entity "${value}" is not kebab-case`,
          );
        }
      }
    }
  }

  const clientFile = join(root, 'libs/ts-lib-api-client/src/bff-client.ts');
  if (existsSync(clientFile)) {
    const content = readFileSync(clientFile, 'utf8');
    const block = extractBracketBlock(content, 'BFF_ENTITIES', 'as const;');
    if (block) {
      for (const value of collectQuotedStrings(block)) {
        if (!isKebabCaseRoute(value)) {
          violations.push(
            `libs/ts-lib-api-client/src/bff-client.ts: entity "${value}" is not kebab-case`,
          );
        }
      }
    }
  }

  const openApiFile = join(root, 'bffs/web-bff/openapi.json');
  if (existsSync(openApiFile)) {
    try {
      const parsed = JSON.parse(readFileSync(openApiFile, 'utf8')) as {
        paths?: Record<string, unknown>;
      };
      const paths = parsed.paths ?? {};
      const pathKeys = Object.keys(paths);
      for (let i = 0; i < pathKeys.length; i++) {
        const pathKey = pathKeys[i];
        const segments = pathKey.split('/').filter(Boolean);
        const entitySegment = (segments[1] ?? segments[0] ?? '').split('{')[0].replace(/\/$/, '');
        if (entitySegment !== '' && !isKebabCaseRoute(entitySegment)) {
          violations.push(`bffs/web-bff/openapi.json: path "${pathKey}" is not kebab-case`);
        }
      }
    } catch {
      violations.push('bffs/web-bff/openapi.json: unable to parse OpenAPI JSON');
    }
  }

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
