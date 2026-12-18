import type { ReviewFlag } from '@memorywell/ts-lib-domain';

/**
 * A flag document as stored in Cosmos: the domain model plus the document
 * fields the BFF keeps alongside it. Everything past `ReviewFlag` is optional
 * because the BFF returns untyped documents.
 */
export interface ReviewFlagDocument extends ReviewFlag {
  chronicleId?: string;
  householdId?: string;
  contributorId?: string;
}

/**
 * Contributor document shape relevant to an alias apply: displayAlias is a
 * per-chronicle map on seeded documents, but legacy docs may hold a plain
 * string.
 */
export interface ContributorDocument {
  id: string;
  displayAlias?: string | Record<string, string>;
}

/** Fill in the fields the BFF documents may omit so the template can rely on them. */
export function normalizeFlag(doc: ReviewFlagDocument): ReviewFlagDocument {
  const requestedAlias = doc.requestedAlias?.trim();
  return {
    ...doc,
    type: doc.type ?? (requestedAlias ? 'alias' : 'memory'),
    reason: doc.reason ?? 'No reason provided',
    score: typeof doc.score === 'number' ? doc.score : 0,
    authorAlias: doc.authorAlias ?? 'Unknown contributor',
    contentPreview: doc.contentPreview ?? '',
    status: doc.status ?? 'pending',
    timestamp: doc.timestamp ?? '',
  };
}

/** Human label for a flag's status, distinguishing alias outcomes from memory ones. */
export function flagStatusLabel(flag: Pick<ReviewFlag, 'status' | 'type'>): string {
  switch (flag.status) {
    case 'approved':
      return flag.type === 'alias' ? 'Applied' : 'Approved';
    case 'dismissed':
      return flag.type === 'alias' ? 'Rejected' : 'Dismissed';
    case 'hidden':
      return 'Hidden';
    default:
      return 'Pending';
  }
}

/** Whether an alias request carries everything an apply needs. */
export function canApplyAlias(flag: ReviewFlagDocument): boolean {
  return Boolean(flag.contributorId) && Boolean(flag.requestedAlias);
}

/**
 * Merge a new alias into a contributor's displayAlias value (plain string or
 * per-chronicle map).
 */
export function withAlias(
  current: unknown,
  chronicleId: string | undefined,
  alias: string,
): unknown {
  if (current && typeof current === 'object') {
    return { ...(current as Record<string, string>), [chronicleId ?? '']: alias };
  }
  return alias;
}

/** Read the alias in force for one chronicle from a displayAlias value. */
export function aliasForChronicle(
  current: unknown,
  chronicleId: string | undefined,
): string | undefined {
  if (current && typeof current === 'object') {
    return (current as Record<string, string>)[chronicleId ?? ''];
  }
  return current as string | undefined;
}
