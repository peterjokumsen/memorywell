export const MANIFEST_FILENAME = 'bicep.project.json';
export const BICEP_PLATFORM_TAG = 'platform:bicep';

const ALLOWED_MANIFEST_KEYS = new Set(['$schema', 'name', 'include', 'exclude', 'tags']);

export interface BicepProjectManifest {
  name: string;
  include?: string[];
  exclude?: string[];
  tags?: string[];
}

export interface BicepProjectDescriptor {
  name: string;
  root: string;
  manifestPath: string;
  include: string[];
  exclude: string[];
  tags: string[];
}

export interface ManifestParseResult {
  manifest?: BicepProjectManifest;
  errors: string[];
}

function isNonEmptyString(value: unknown): value is string {
  return typeof value === 'string' && value.trim().length > 0;
}

function readStringArray(
  value: unknown,
  field: string,
  manifestPath: string,
  errors: string[],
  { allowEmpty = true }: { allowEmpty?: boolean } = {},
): string[] | undefined {
  if (value === undefined) {
    return undefined;
  }
  if (!Array.isArray(value)) {
    errors.push(`${manifestPath}: "${field}" must be an array of strings.`);
    return undefined;
  }
  if (!allowEmpty && value.length === 0) {
    errors.push(`${manifestPath}: "${field}" must not be empty.`);
    return undefined;
  }
  const strings: string[] = [];
  for (const item of value) {
    if (!isNonEmptyString(item)) {
      errors.push(`${manifestPath}: "${field}" entries must be non-empty strings.`);
      return undefined;
    }
    strings.push(item.trim());
  }
  return strings;
}

export function parseManifestContent(content: string, manifestPath: string): ManifestParseResult {
  const errors: string[] = [];
  let raw: unknown;
  try {
    raw = JSON.parse(content);
  } catch (error) {
    const detail = error instanceof Error ? error.message : String(error);
    return { errors: [`${manifestPath}: invalid JSON (${detail}).`] };
  }

  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) {
    return { errors: [`${manifestPath}: manifest must be a JSON object.`] };
  }

  const record = raw as Record<string, unknown>;
  for (const key of Object.keys(record)) {
    if (!ALLOWED_MANIFEST_KEYS.has(key)) {
      errors.push(`${manifestPath}: unknown manifest field "${key}".`);
    }
  }

  if (!isNonEmptyString(record.name)) {
    errors.push(`${manifestPath}: "name" is required and must be a non-empty string.`);
  }

  const include = readStringArray(record.include, 'include', manifestPath, errors);
  const exclude = readStringArray(record.exclude, 'exclude', manifestPath, errors);
  const tags = readStringArray(record.tags, 'tags', manifestPath, errors);

  if (errors.length > 0) {
    return { errors };
  }

  return {
    manifest: {
      name: (record.name as string).trim(),
      include,
      exclude,
      tags,
    },
    errors: [],
  };
}

export function isWithinRoot(filePath: string, root: string): boolean {
  if (root === '.') {
    return true;
  }
  return filePath === root || filePath.startsWith(`${root}/`);
}

export function isNestedProjectRoot(candidateRoot: string, otherRoot: string): boolean {
  if (candidateRoot === otherRoot || otherRoot === '.') {
    return false;
  }
  if (candidateRoot === '.') {
    return true;
  }
  return otherRoot.startsWith(`${candidateRoot}/`);
}
