import { describe, expect, it } from 'vitest';
import {
  aliasForChronicle,
  canContribute,
  canManageCircle,
  canReviewFlags,
  displayAliasLabel,
  formatCadenceLabel,
  isOwnerRole,
  isRecipientRole,
  isValidAlias,
  LEGACY_DISPLAY_ALIAS_KEY,
  normalizeContributor,
  normalizeDisplayAlias,
  resolveDisplayAlias,
  withAlias,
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
