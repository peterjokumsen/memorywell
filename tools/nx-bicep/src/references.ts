export type ReferenceKind = 'module' | 'import' | 'using' | 'load';

export interface RawBicepReference {
  kind: ReferenceKind;
  specifier: string;
  literal: boolean;
  line: number;
}

interface Token {
  type: 'word' | 'string' | 'symbol';
  value: string;
  line: number;
  literal: boolean;
}

interface QuotedStringResult {
  value: string;
  literal: boolean;
  next: number;
  newlines: number;
}

interface ReferenceParseResult {
  reference: RawBicepReference;
  nextIndex: number;
}

const LOAD_FUNCTIONS = new Set([
  'loadTextContent',
  'loadJsonContent',
  'loadFileAsBase64',
  'loadYamlContent',
]);

const STATEMENT_WORDS = new Set(['module', 'using', 'param', 'var', 'resource', 'output']);

function isWordStart(char: string): boolean {
  return /[A-Za-z_]/.test(char);
}

function isWordPart(char: string): boolean {
  return /\w/.test(char);
}

function readInterpolation(source: string, start: number): QuotedStringResult {
  let index = start + 2;
  let depth = 1;
  let value = '${';
  let newlines = 0;
  while (index < source.length && depth > 0) {
    const char = source[index];
    if (char === '\n') {
      newlines += 1;
    }
    if (char === "'") {
      const inner = readQuotedString(source, index);
      newlines += inner.newlines;
      value += `'${inner.value}'`;
      index = inner.next;
      continue;
    }
    if (char === '{') {
      depth += 1;
    } else if (char === '}') {
      depth -= 1;
    }
    value += char;
    index += 1;
  }
  return { value, literal: false, next: index, newlines };
}

function readQuotedString(source: string, start: number): QuotedStringResult {
  let index = start + 1;
  let value = '';
  let literal = true;
  let newlines = 0;
  while (index < source.length) {
    const char = source[index];
    if (char === '\n') {
      newlines += 1;
    }
    if (char === '\\' && index + 1 < source.length) {
      value += source[index + 1];
      index += 2;
      continue;
    }
    if (char === "'" && source[index + 1] === "'") {
      value += "'";
      index += 2;
      continue;
    }
    if (char === '$' && source[index + 1] === '{') {
      literal = false;
      const interpolation = readInterpolation(source, index);
      value += interpolation.value;
      newlines += interpolation.newlines;
      index = interpolation.next;
      continue;
    }
    if (char === "'") {
      return { value, literal, next: index + 1, newlines };
    }
    value += char;
    index += 1;
  }
  return { value, literal, next: index, newlines };
}

function readTripleString(source: string, start: number): QuotedStringResult {
  let index = start + 3;
  let value = '';
  let literal = true;
  let newlines = 0;
  while (index < source.length) {
    if (source.startsWith("'''", index)) {
      return { value, literal, next: index + 3, newlines };
    }
    if (source[index] === '\n') {
      newlines += 1;
    }
    if (source[index] === '$' && source[index + 1] === '{') {
      literal = false;
    }
    value += source[index];
    index += 1;
  }
  return { value, literal: false, next: index, newlines };
}

function skipLineComment(source: string, index: number): number {
  let cursor = index + 2;
  while (cursor < source.length && source[cursor] !== '\n') {
    cursor += 1;
  }
  return cursor;
}

function skipBlockComment(source: string, index: number): { index: number; newlines: number } {
  let cursor = index + 2;
  let newlines = 0;
  while (cursor < source.length && !(source[cursor] === '*' && source[cursor + 1] === '/')) {
    if (source[cursor] === '\n') {
      newlines += 1;
    }
    cursor += 1;
  }
  return { index: cursor + 2, newlines };
}

function lexStringToken(
  source: string,
  index: number,
  line: number,
): { token: Token; nextIndex: number; nextLine: number } {
  const quoted = source.startsWith("'''", index)
    ? readTripleString(source, index)
    : readQuotedString(source, index);
  return {
    token: { type: 'string', value: quoted.value, literal: quoted.literal, line },
    nextIndex: quoted.next,
    nextLine: line + quoted.newlines,
  };
}

function lexWordToken(
  source: string,
  index: number,
  line: number,
): { token: Token; nextIndex: number } {
  let end = index + 1;
  while (end < source.length && isWordPart(source[end])) {
    end += 1;
  }
  return {
    token: { type: 'word', value: source.slice(index, end), literal: true, line },
    nextIndex: end,
  };
}

export function lexBicep(source: string): Token[] {
  const tokens: Token[] = [];
  let index = 0;
  let line = 1;
  while (index < source.length) {
    const char = source[index];
    if (char === '\n') {
      line += 1;
      index += 1;
      continue;
    }
    if (/\s/.test(char)) {
      index += 1;
      continue;
    }
    if (char === '/' && source[index + 1] === '/') {
      index = skipLineComment(source, index);
      continue;
    }
    if (char === '/' && source[index + 1] === '*') {
      const comment = skipBlockComment(source, index);
      line += comment.newlines;
      index = comment.index;
      continue;
    }
    if (char === "'") {
      const stringToken = lexStringToken(source, index, line);
      tokens.push(stringToken.token);
      line = stringToken.nextLine;
      index = stringToken.nextIndex;
      continue;
    }
    if (isWordStart(char)) {
      const wordToken = lexWordToken(source, index, line);
      tokens.push(wordToken.token);
      index = wordToken.nextIndex;
      continue;
    }
    tokens.push({ type: 'symbol', value: char, literal: true, line });
    index += 1;
  }
  return tokens;
}

function parseImportReference(tokens: Token[], startIndex: number): ReferenceParseResult | null {
  const first = tokens[startIndex + 1];
  if (!first) {
    return null;
  }
  if (first.type === 'string') {
    return {
      reference: {
        kind: 'import',
        specifier: first.value,
        literal: first.literal,
        line: first.line,
      },
      nextIndex: startIndex + 1,
    };
  }
  for (let index = startIndex + 1; index < tokens.length; index += 1) {
    const token = tokens[index];
    if (token.type === 'word' && token.value === 'from') {
      const pathToken = tokens[index + 1];
      if (pathToken?.type === 'string') {
        return {
          reference: {
            kind: 'import',
            specifier: pathToken.value,
            literal: pathToken.literal,
            line: pathToken.line,
          },
          nextIndex: index + 1,
        };
      }
      return null;
    }
    if (
      (token.type === 'word' && STATEMENT_WORDS.has(token.value)) ||
      (token.type === 'symbol' && token.value === '=')
    ) {
      return null;
    }
  }
  return null;
}

function parseModuleReference(tokens: Token[], index: number): ReferenceParseResult | null {
  const name = tokens[index + 1];
  const path = tokens[index + 2];
  if (name?.type !== 'word' || path?.type !== 'string') {
    return null;
  }
  return {
    reference: { kind: 'module', specifier: path.value, literal: path.literal, line: path.line },
    nextIndex: index + 2,
  };
}

function parseUsingReference(tokens: Token[], index: number): ReferenceParseResult | null {
  const next = tokens[index + 1];
  if (next?.type !== 'string') {
    return null;
  }
  return {
    reference: { kind: 'using', specifier: next.value, literal: next.literal, line: next.line },
    nextIndex: index + 1,
  };
}

function parseLoadReference(tokens: Token[], index: number): ReferenceParseResult | null {
  const open = tokens[index + 1];
  if (open?.type !== 'symbol' || open.value !== '(') {
    return null;
  }
  const argument = tokens[index + 2];
  if (!argument) {
    return null;
  }
  if (argument.type === 'string') {
    return {
      reference: {
        kind: 'load',
        specifier: argument.value,
        literal: argument.literal,
        line: argument.line,
      },
      nextIndex: index + 2,
    };
  }
  return {
    reference: { kind: 'load', specifier: '', literal: false, line: argument.line },
    nextIndex: index + 1,
  };
}

function parseReferenceAt(tokens: Token[], index: number): ReferenceParseResult | null {
  const token = tokens[index];
  if (token.type !== 'word') {
    return null;
  }
  switch (token.value) {
    case 'module':
      return parseModuleReference(tokens, index);
    case 'using':
      return parseUsingReference(tokens, index);
    case 'import':
      return parseImportReference(tokens, index);
    default:
      return LOAD_FUNCTIONS.has(token.value) ? parseLoadReference(tokens, index) : null;
  }
}

export function parseBicepReferences(source: string): RawBicepReference[] {
  const tokens = lexBicep(source);
  const references: RawBicepReference[] = [];
  let index = 0;
  while (index < tokens.length) {
    const result = parseReferenceAt(tokens, index);
    if (!result) {
      index += 1;
      continue;
    }
    references.push(result.reference);
    index = result.nextIndex + 1;
  }
  return references;
}
