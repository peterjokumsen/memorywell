import { describe, expect, it } from 'vitest';
import {
  aliasForChronicle,
  cadenceForChronicle,
  canContribute,
  canManageCircle,
  canReviewFlags,
  canViewMemory,
  clearMemoryDraft,
  clearMemoryDraftsForIdentity,
  displayAliasLabel,
  filterVisibleMemories,
  formatCadenceLabel,
  isOwnerRole,
  isRecipientRole,
  isValidAlias,
  LEGACY_DISPLAY_ALIAS_KEY,
  loadMemoryDraft,
  memoryDraftKey,
  normalizeCadenceMap,
  normalizeContributor,
  normalizeDisplayAlias,
  resolveDisplayAlias,
  saveMemoryDraft,
  withAlias,
  withCadence,
  type DraftStorage,
} from './index';

describe('domain permissions', () => {
  it('grants review and circle management only to Owner', () => {
    expect(isOwnerRole('Owner')).toBe(true);
    expect(canReviewFlags('Owner')).toBe(true);
    expect(canManageCircle('Owner')).toBe(true);

    expect(canReviewFlags('Full Contributor')).toBe(false);
    expect(canManageCircle('Observer')).toBe(false);
  });

  it('allows contribution for Owner and Full Contributor', () => {
    expect(canContribute('Owner')).toBe(true);
    expect(canContribute('Full Contributor')).toBe(true);
    expect(canContribute('Observer')).toBe(false);
    expect(canContribute('Recipient')).toBe(false);
  });

  it('identifies locked Recipient accounts', () => {
    expect(isRecipientRole('Recipient')).toBe(true);
    expect(isRecipientRole('Owner')).toBe(false);
    expect(isRecipientRole('Full Contributor')).toBe(false);
    expect(isRecipientRole('Observer')).toBe(false);
    expect(isRecipientRole(undefined)).toBe(false);
  });
});

describe('memory visibility helpers', () => {
  const memories = [
    { id: 'public-other', contributorId: 'user-2' },
    { id: 'private-other', contributorId: 'user-2', isPrivate: true },
    { id: 'private-mine', contributorId: 'user-1', isPrivate: true },
  ];

  it('shows all memories to owners and only own memories to contributors', () => {
    expect(filterVisibleMemories(memories, 'Owner', 'user-1')).toHaveLength(3);
    expect(filterVisibleMemories(memories, 'Full Contributor', 'user-1').map((m) => m.id)).toEqual([
      'private-mine',
    ]);
  });

  it('shows only non-private memories to observers and none to recipients', () => {
    expect(filterVisibleMemories(memories, 'Observer', 'user-3').map((m) => m.id)).toEqual([
      'public-other',
    ]);
    expect(canViewMemory(memories[0], 'Recipient', 'user-1')).toBe(false);
  });
});

describe('cadence and alias helpers', () => {
  it('formats cadence labels', () => {
    expect(formatCadenceLabel('special-occasions')).toBe('Special Occasions');
    expect(formatCadenceLabel('none')).toBe('Paused');
  });

  it('validates display aliases', () => {
    expect(isValidAlias('Nana')).toBe(true);
    expect(isValidAlias('   ')).toBe(false);
    expect(isValidAlias('a'.repeat(61))).toBe(false);
  });
});

describe('display alias helpers', () => {
  it('keeps per-chronicle maps as the canonical shape', () => {
    expect(normalizeDisplayAlias({ c1: 'Gaga', c2: 'Granny' })).toEqual({
      c1: 'Gaga',
      c2: 'Granny',
    });
  });

  it('normalises legacy strings under a fallback key', () => {
    expect(normalizeDisplayAlias(' Auntie ')).toEqual({
      [LEGACY_DISPLAY_ALIAS_KEY]: 'Auntie',
    });
    expect(normalizeDisplayAlias(undefined)).toEqual({});
    expect(normalizeDisplayAlias(42)).toEqual({});
  });

  it('normalises untyped contributor documents on read', () => {
    const contributor = normalizeContributor({
      id: 'p1',
      name: 'June',
      displayAlias: 'Grandma June',
    });
    expect(contributor.displayAlias).toEqual({ [LEGACY_DISPLAY_ALIAS_KEY]: 'Grandma June' });
    expect(contributor.cadence).toBe('monthly');
    expect(contributor.promptCadence).toEqual({});
  });

  it('resolves and merges per-chronicle cadence with legacy fallback', () => {
    const contributor = normalizeContributor({
      id: 'p1',
      cadence: 'monthly',
      promptCadence: { c1: 'weekly', c2: 'none', invalid: 'hourly' },
    });
    expect(contributor.promptCadence).toEqual({ c1: 'weekly', c2: 'none' });
    expect(cadenceForChronicle(contributor, 'c1')).toBe('weekly');
    expect(cadenceForChronicle(contributor, 'c2')).toBe('none');
    expect(cadenceForChronicle(contributor, 'c3')).toBe('monthly');
    expect(cadenceForChronicle({ cadence: 'special-occasions' }, 'c1')).toBe('special-occasions');
    expect(cadenceForChronicle({ promptCadence: { c1: 'weekly' } }, 'c1')).toBe('weekly');
    expect(cadenceForChronicle({}, 'c1')).toBe('monthly');
    expect(normalizeCadenceMap('weekly')).toEqual({ '*': 'weekly' });
    expect(normalizeCadenceMap({ c1: 'weekly', bad: 'hourly' })).toEqual({ c1: 'weekly' });
    expect(withCadence({ c1: 'weekly', c2: 'none' }, 'c1', 'monthly')).toEqual({
      c1: 'monthly',
      c2: 'none',
    });
  });

  it('updates only the target chronicle and preserves the rest', () => {
    expect(withAlias({ c1: 'Auntie', c2: 'Tia' }, 'c1', 'Aunt')).toEqual({
      c1: 'Aunt',
      c2: 'Tia',
    });
  });

  it('applies a chronicle alias on top of a legacy fallback without renaming others', () => {
    const updated = withAlias('Auntie', 'c1', 'Aunt');
    expect(updated).toEqual({ [LEGACY_DISPLAY_ALIAS_KEY]: 'Auntie', c1: 'Aunt' });
    expect(aliasForChronicle(updated, 'c1')).toBe('Aunt');
    expect(aliasForChronicle(updated, 'c2')).toBe('Auntie');
  });

  it('reads aliases and labels contributors without stringifying maps', () => {
    expect(aliasForChronicle({ c1: 'Auntie' }, 'c1')).toBe('Auntie');
    expect(aliasForChronicle({ c1: 'Auntie' }, 'c2')).toBeUndefined();
    expect(resolveDisplayAlias({ c1: 'Gaga', c2: 'Granny' }, 'c2')).toBe('Granny');
    expect(resolveDisplayAlias({ c1: 'Gaga', c2: 'Granny' })).toBe('Gaga');
    expect(displayAliasLabel({ c1: 'Gaga', c2: 'Granny' })).toBe('Gaga, Granny');
    expect(displayAliasLabel({ c1: 'Gaga', c2: 'Granny' }, 'c2')).toBe('Granny');
  });
});

describe('session-scoped memory drafts', () => {
  function memoryStorage(): DraftStorage {
    const entries = new Map<string, string>();
    return {
      get length() {
        return entries.size;
      },
      key: (index: number) => [...entries.keys()][index] ?? null,
      getItem: (key: string) => entries.get(key) ?? null,
      setItem: (key: string, value: string) => void entries.set(key, value),
      removeItem: (key: string) => void entries.delete(key),
    };
  }

  it('scopes keys by authenticated identity, household and chronicle', () => {
    expect(memoryDraftKey({ userId: 'u1', householdId: 'h1', chronicleId: 'c1' })).toBe(
      'mw-memory-draft:u1:h1:c1',
    );
    expect(memoryDraftKey({ userId: 'u1', householdId: 'h1', chronicleId: null })).toBeNull();
    expect(memoryDraftKey({ userId: null, householdId: 'h1', chronicleId: 'c1' })).toBeNull();
  });

  it('saves, loads and clears a draft safely for one scope', () => {
    const storage = memoryStorage();
    const scope = { userId: 'u1', householdId: 'h1', chronicleId: 'c1' };
    saveMemoryDraft(
      scope,
      { text: ' A memory ', alias: 'Nana', tags: 'beach', isPrivate: true, cadence: 'weekly' },
      storage,
    );
    expect(loadMemoryDraft(scope, storage)).toEqual({
      text: ' A memory ',
      alias: 'Nana',
      tags: 'beach',
      isPrivate: true,
      cadence: 'weekly',
    });
    expect(loadMemoryDraft({ ...scope, chronicleId: 'c2' }, storage)).toBeNull();
    clearMemoryDraft(scope, storage);
    expect(loadMemoryDraft(scope, storage)).toBeNull();
  });

  it('handles malformed payloads and unavailable storage without throwing', () => {
    const storage = memoryStorage();
    storage.setItem('mw-memory-draft:u1:h1:c1', 'not json');
    expect(
      loadMemoryDraft({ userId: 'u1', householdId: 'h1', chronicleId: 'c1' }, storage),
    ).toBeNull();
    expect(
      loadMemoryDraft({ userId: 'u1', householdId: 'h1', chronicleId: 'c1' }, null),
    ).toBeNull();
  });

  it('clears every draft for one identity on sign-out or revocation', () => {
    const storage = memoryStorage();
    saveMemoryDraft(
      { userId: 'u1', householdId: 'h1', chronicleId: 'c1' },
      { text: 'One', alias: 'Nana', tags: '', isPrivate: false },
      storage,
    );
    saveMemoryDraft(
      { userId: 'u1', householdId: 'h2', chronicleId: 'c2' },
      { text: 'Two', alias: 'Nana', tags: '', isPrivate: false },
      storage,
    );
    saveMemoryDraft(
      { userId: 'u2', householdId: 'h1', chronicleId: 'c1' },
      { text: 'Other', alias: 'Pop', tags: '', isPrivate: false },
      storage,
    );

    clearMemoryDraftsForIdentity('u1', storage);

    expect(
      loadMemoryDraft({ userId: 'u1', householdId: 'h1', chronicleId: 'c1' }, storage),
    ).toBeNull();
    expect(
      loadMemoryDraft({ userId: 'u2', householdId: 'h1', chronicleId: 'c1' }, storage),
    ).not.toBeNull();
    expect(storage).toHaveLength(1);
  });
});
