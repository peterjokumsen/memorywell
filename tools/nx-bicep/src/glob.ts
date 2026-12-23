/**
 * Small, dependency-free glob matcher for manifest ownership patterns.
 * Supported syntax: `*` (single path segment fragment), `**` (any number of
 * segments), `?` (one non-slash character) and `{a,b}` alternation.
 * Patterns are posix relative paths without leading `/` or `..` segments.
 */
export function validateGlob(pattern: string): string | null {
  if (pattern.trim().length === 0) {
    return 'glob must not be empty';
  }
  if (pattern.startsWith('/') || pattern.includes('\\')) {
    return 'glob must be a relative posix path without backslashes';
  }
  if (pattern.includes('***')) {
    return 'glob contains unsupported "***"';
  }
  const segments = pattern.split('/');
  if (segments.includes('..')) {
    return 'glob must not contain ".." segments';
  }
  if (segments.some((segment) => segment.includes('**') && segment !== '**')) {
    return 'glob "**" must be a full segment';
  }
  if (countChar(pattern, '{') !== countChar(pattern, '}')) {
    return 'glob has unbalanced braces';
  }
  return null;
}

function countChar(value: string, char: string): number {
  return value.split(char).length - 1;
}

function escapeRegExp(char: string): string {
  return char.replace(/[.*+?^${}()|[\]\\]/g, (match) => `\\${match}`);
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
      index = appendStarSegment(pattern, index, (value) => {
        source += value;
      });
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

function appendStarSegment(
  pattern: string,
  index: number,
  append: (value: string) => void,
): number {
  if (pattern[index + 1] !== '*') {
    append('[^/]*');
    return index;
  }
  if (pattern[index + 2] === '/') {
    append('(?:.*/)?');
    return index + 2;
  }
  append('.*');
  return index + 1;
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
