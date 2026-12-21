import type { Contributor, ReviewFlag } from '@memorywell/ts-lib-domain';

export { aliasForChronicle, withAlias } from '@memorywell/ts-lib-domain';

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

/** Contributor document shape relevant to an alias apply. */
export type ContributorDocument = Pick<Contributor, 'id' | 'displayAlias'>;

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
