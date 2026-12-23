/**
 * Small, dependency-free glob matcher for manifest ownership patterns.
 * Supported syntax: `*` (single path segment fragment), `**` (any number of
 * segments), `?` (one non-slash character) and `{a,b}` alternation.
 * Patterns are posix relative paths without leading `/` or `..` segments.
 */
export function validateGlob(pattern: string): string | null {
  if (!pattern || pattern.trim().length === 0) {
    return 'glob must not be empty';
  }
  if (pattern.startsWith('/') || pattern.includes('\\')) {
    return 'glob must be a relative posix path without backslashes';
  }
  const segments = pattern.split('/');
  if (segments.some((segment) => segment === '..')) {
    return 'glob must not contain ".." segments';
  }
  if (pattern.includes('***')) {
    return 'glob contains unsupported "***"';
  }
  if (pattern.endsWith('**') && !pattern.endsWith('/**') && pattern !== '**') {
    // Allow patterns like `**` and `dir/**`; reject `foo**`/`**bar` ambiguity.
    if (!pattern.includes('**/')) {
      return 'glob "**" must be a full segment';
    }
  }
  if (pattern.includes('**') && !pattern.split('/').includes('**')) {
    return 'glob "**" must be a full segment';
  }
  const openBraces = (pattern.match(/{/g) ?? []).length;
  const closeBraces = (pattern.match(/}/g) ?? []).length;
  if (openBraces !== closeBraces) {
    return 'glob has unbalanced braces';
  }
  return null;
}

function escapeRegExp(char: string): string {
  return char.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
}

function expandBraces(pattern: string): string[] {
  const openIndex = pattern.indexOf('{');
  if (openIndex === -1) {
    return [pattern];
  }
  const closeIndex = pattern.indexOf('}', openIndex);
  if (closeIndex === -1) {
    return [pattern];
  }
  const prefix = pattern.slice(0, openIndex);
  const suffix = pattern.slice(closeIndex + 1);
  const options = pattern.slice(openIndex + 1, closeIndex).split(',');
  return options.flatMap((option) => expandBraces(`${prefix}${option}${suffix}`));
}

function globToRegExpSource(pattern: string): string {
  let source = '';
  for (let index = 0; index < pattern.length; index += 1) {
    const char = pattern[index];
    if (char === '*') {
      if (pattern[index + 1] === '*') {
        const nextIsSlash = pattern[index + 2] === '/';
        if (nextIsSlash) {
          // `**/` matches zero or more path segments.
          source += '(?:.*/)?';
          index += 2;
        } else {
          source += '.*';
          index += 1;
        }
      } else {
        source += '[^/]*';
      }
      continue;
    }
    if (char === '?') {
      source += '[^/]';
      continue;
    }
    source += escapeRegExp(char);
  }
  return source;
}

export function globToRegExp(pattern: string): RegExp {
  const alternatives = expandBraces(pattern).map(globToRegExpSource);
  return new RegExp(`^(?:${alternatives.join('|')})$`);
}

export function matchesGlob(relativePath: string, pattern: string): boolean {
  return globToRegExp(pattern).test(relativePath);
}

export function matchesAnyGlob(relativePath: string, patterns: string[]): boolean {
  return patterns.some((pattern) => matchesGlob(relativePath, pattern));
}
