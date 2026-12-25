import { describe, expect, it } from 'vitest';
import {
  aliasForChronicle,
  canApplyAlias,
  flagStatusLabel,
  isPotentialDuplicate,
  normalizeFlag,
  ReviewFlagDocument,
  withAlias,
} from './review-flag.model';

const baseFlag: ReviewFlagDocument = {
  id: 'f1',
  type: 'memory',
  reason: 'Sensitive',
  score: 0.5,
  authorAlias: 'Gaga',
  contentPreview: 'A memory',
  status: 'pending',
  timestamp: '2026-01-01T00:00:00Z',
};

describe('normalizeFlag', () => {
  it('keeps complete documents intact', () => {
    expect(normalizeFlag(baseFlag)).toEqual(baseFlag);
  });

  it('fills defaults for missing fields', () => {
    const flag = normalizeFlag({ id: 'f2' } as ReviewFlagDocument);
    expect(flag.type).toBe('memory');
    expect(flag.reason).toBe('No reason provided');
    expect(flag.score).toBe(0);
    expect(flag.authorAlias).toBe('Unknown contributor');
    expect(flag.contentPreview).toBe('');
    expect(flag.status).toBe('pending');
    expect(flag.timestamp).toBe('');
  });

  it('infers an alias type when an alias was requested', () => {
    const flag = normalizeFlag({ id: 'f3', requestedAlias: 'Aunt' } as ReviewFlagDocument);
    expect(flag.type).toBe('alias');
  });

  it('keeps an explicit type over the inference', () => {
    const flag = normalizeFlag({
      id: 'f4',
      type: 'memory',
      requestedAlias: 'Aunt',
    } as ReviewFlagDocument);
    expect(flag.type).toBe('memory');
  });

  it('keeps a non-numeric score at zero', () => {
    const flag = normalizeFlag({ id: 'f5', score: 'high' } as unknown as ReviewFlagDocument);
    expect(flag.score).toBe(0);
  });
});

describe('flagStatusLabel', () => {
  it('labels memory statuses', () => {
    expect(flagStatusLabel({ ...baseFlag, status: 'pending' })).toBe('Pending review');
    expect(flagStatusLabel({ ...baseFlag, status: 'approved' })).toBe('Approved');
    expect(flagStatusLabel({ ...baseFlag, status: 'dismissed' })).toBe('Dismissed');
    expect(flagStatusLabel({ ...baseFlag, status: 'hidden' })).toBe('Hidden');
  });

  it('labels alias outcomes distinctly', () => {
    const alias = { ...baseFlag, type: 'alias' as const };
    expect(flagStatusLabel({ ...alias, status: 'approved' })).toBe('Applied');
    expect(flagStatusLabel({ ...alias, status: 'dismissed' })).toBe('Rejected');
    expect(flagStatusLabel({ ...alias, status: 'pending' })).toBe('Pending review');
  });
});

describe('canApplyAlias', () => {
  it('requires both a contributor and a requested alias', () => {
    expect(canApplyAlias({ ...baseFlag, contributorId: 'c1', requestedAlias: 'Aunt' })).toBe(true);
    expect(canApplyAlias({ ...baseFlag, contributorId: 'c1' })).toBe(false);
    expect(canApplyAlias({ ...baseFlag, requestedAlias: 'Aunt' })).toBe(false);
  });
});

describe('isPotentialDuplicate', () => {
  it('detects duplicate memory flags by reason or authorized candidate data', () => {
    expect(isPotentialDuplicate({ ...baseFlag, reason: 'Possible duplicate' })).toBe(true);
    expect(
      isPotentialDuplicate({
        ...baseFlag,
        reason: 'Needs review',
        duplicateCandidate: { text: 'Other memory' },
      }),
    ).toBe(true);
    expect(isPotentialDuplicate({ ...baseFlag, reason: 'Sensitive detail' })).toBe(false);
    expect(isPotentialDuplicate({ ...baseFlag, type: 'alias', reason: 'Duplicate alias' })).toBe(
      false,
    );
  });
});

describe('withAlias', () => {
  it('keeps a legacy string as a fallback while targeting the chronicle', () => {
    expect(withAlias('Auntie', 'chron-1', 'Aunt')).toEqual({
      '*': 'Auntie',
      'chron-1': 'Aunt',
    });
  });

  it('merges into a per-chronicle map', () => {
    expect(withAlias({ 'chron-1': 'Auntie', 'chron-2': 'Tia' }, 'chron-1', 'Aunt')).toEqual({
      'chron-1': 'Aunt',
      'chron-2': 'Tia',
    });
  });

  it('creates a per-chronicle map entry when no alias exists yet', () => {
    expect(withAlias(undefined, 'chron-1', 'Aunt')).toEqual({ 'chron-1': 'Aunt' });
  });
});

describe('aliasForChronicle', () => {
  it('reads the entry for the chronicle from a map', () => {
    expect(aliasForChronicle({ 'chron-1': 'Auntie' }, 'chron-1')).toBe('Auntie');
    expect(aliasForChronicle({ 'chron-1': 'Auntie' }, 'chron-2')).toBeUndefined();
  });

  it('falls back to the legacy alias for other chronicles', () => {
    expect(aliasForChronicle('Auntie', 'chron-1')).toBe('Auntie');
  });

  it('returns undefined for a missing alias', () => {
    expect(aliasForChronicle(undefined, 'chron-1')).toBeUndefined();
  });
});
