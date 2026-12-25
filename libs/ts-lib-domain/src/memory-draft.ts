export interface MemoryDraft {
  text: string;
  alias: string;
  tags: string;
  isPrivate: boolean;
  cadence?: string;
}

export interface MemoryDraftScope {
  userId?: string | null;
  householdId?: string | null;
  chronicleId?: string | null;
}

export interface DraftStorage {
  readonly length: number;
  key(index: number): string | null;
  getItem(key: string): string | null;
  setItem(key: string, value: string): void;
  removeItem(key: string): void;
}

const DRAFT_PREFIX = 'mw-memory-draft:';

function defaultDraftStorage(): DraftStorage | null {
  try {
    return typeof sessionStorage === 'undefined' ? null : sessionStorage;
  } catch {
    return null;
  }
}

/** Stable session-scoped key bound to the authenticated contributor and chronicle. */
export function memoryDraftKey(scope: MemoryDraftScope): string | null {
  const userId = scope.userId?.trim();
  const householdId = scope.householdId?.trim();
  const chronicleId = scope.chronicleId?.trim();
  if (!userId || !householdId || !chronicleId) return null;
  return `${DRAFT_PREFIX}${encodeURIComponent(userId)}:${encodeURIComponent(householdId)}:${encodeURIComponent(chronicleId)}`;
}

function sanitizeDraft(value: unknown): MemoryDraft | null {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return null;
  const record = value as Record<string, unknown>;
  return {
    text: typeof record['text'] === 'string' ? record['text'] : '',
    alias: typeof record['alias'] === 'string' ? record['alias'] : '',
    tags: typeof record['tags'] === 'string' ? record['tags'] : '',
    isPrivate: record['isPrivate'] === true,
    cadence: typeof record['cadence'] === 'string' ? record['cadence'] : undefined,
  };
}

export function loadMemoryDraft(
  scope: MemoryDraftScope,
  storage: DraftStorage | null = defaultDraftStorage(),
): MemoryDraft | null {
  const key = memoryDraftKey(scope);
  if (!key || !storage) return null;
  try {
    const raw = storage.getItem(key);
    return raw ? sanitizeDraft(JSON.parse(raw)) : null;
  } catch {
    return null;
  }
}

export function saveMemoryDraft(
  scope: MemoryDraftScope,
  draft: MemoryDraft,
  storage: DraftStorage | null = defaultDraftStorage(),
): void {
  const key = memoryDraftKey(scope);
  if (!key || !storage) return;
  try {
    storage.setItem(key, JSON.stringify(sanitizeDraft(draft) ?? draft));
  } catch {
    /* storage unavailable or full */
  }
}

export function clearMemoryDraft(
  scope: MemoryDraftScope,
  storage: DraftStorage | null = defaultDraftStorage(),
): void {
  const key = memoryDraftKey(scope);
  if (!key || !storage) return;
  try {
    storage.removeItem(key);
  } catch {
    /* storage unavailable */
  }
}

/** Remove every unfinished draft scoped to an authenticated identity. */
export function clearMemoryDraftsForIdentity(
  userId: string | null | undefined,
  storage: DraftStorage | null = defaultDraftStorage(),
): void {
  if (!userId || !storage) return;
  const prefix = `${DRAFT_PREFIX}${encodeURIComponent(userId)}:`;
  try {
    const keys: string[] = [];
    for (let index = 0; index < storage.length; index += 1) {
      const key = storage.key(index);
      if (key?.startsWith(prefix)) keys.push(key);
    }
    for (const key of keys) {
      storage.removeItem(key);
    }
  } catch {
    /* storage unavailable */
  }
}

/** Parse comma-separated memory tags into trimmed unique labels. */
export function parseMemoryTags(value: string): string[] {
  return [
    ...new Set(
      value
        .split(',')
        .map((tag) => tag.trim())
        .filter((tag) => tag.length > 0),
    ),
  ];
}
