import { Injectable } from '@angular/core';
import { defaultBffClient } from '@memorywell/ts-lib-api-client';
import {
  aliasForChronicle,
  ContributorDocument,
  ReviewFlagDocument,
  withAlias,
} from './review-flag.model';

export interface AliasApplyContext {
  householdId?: string;
  chronicleId?: string;
}

/**
 * Applies alias requests from the review queue: contributor alias → history
 * record → flag status, with best-effort rollback if a later write fails.
 *
 * The flag is resolved last on purpose: a failure before that point leaves it
 * pending, so the reviewer can retry.
 */
@Injectable({ providedIn: 'root' })
export class ReviewQueueService {
  async applyAlias(flag: ReviewFlagDocument, context: AliasApplyContext = {}): Promise<void> {
    const contributorId = flag.contributorId;
    const requestedAlias = flag.requestedAlias;
    if (!contributorId || !requestedAlias) {
      throw new Error('Alias request is missing contributor details');
    }
    const chronicleId = context.chronicleId ?? flag.chronicleId;
    const householdId = context.householdId ?? flag.householdId;

    const contributor = householdId
      ? ((await defaultBffClient.listContributors(householdId)).find(
          (item) => item.id === contributorId,
        ) as ContributorDocument | undefined)
      : undefined;
    if (!contributor) {
      throw new Error('Contributor not found in the active household');
    }
    const previousDisplayAlias = contributor.displayAlias;
    const previousAlias = aliasForChronicle(previousDisplayAlias, chronicleId);

    let contributorUpdated = false;
    let historyId: string | null = null;
    try {
      await defaultBffClient.patch('contributors', contributorId, {
        displayAlias: withAlias(previousDisplayAlias, chronicleId, requestedAlias),
      });
      contributorUpdated = true;

      const history = await defaultBffClient.create<{ id: string }>('alias-history', {
        chronicleId,
        householdId,
        contributorId,
        previousAlias,
        newAlias: requestedAlias,
        sourceFlagId: flag.id,
        changedAt: new Date().toISOString(),
      });
      historyId = history.id;

      await defaultBffClient.updateFlagStatus(flag.id, 'approved');
    } catch (err) {
      const rollbackFailed = await this.rollback(
        contributorId,
        contributorUpdated,
        previousDisplayAlias,
        historyId,
      );
      const detail = err instanceof Error && err.message ? `: ${err.message}` : '';
      const suffix = rollbackFailed
        ? ' Some changes could not be rolled back.'
        : ' No changes were kept.';
      throw new Error(`Failed to apply alias${detail}.${suffix}`, { cause: err });
    }
  }

  private async rollback(
    contributorId: string,
    contributorUpdated: boolean,
    previousDisplayAlias: unknown,
    historyId: string | null,
  ): Promise<boolean> {
    let failed = false;
    if (historyId) {
      try {
        await defaultBffClient.delete('alias-history', historyId);
      } catch {
        failed = true;
      }
    }
    if (contributorUpdated) {
      try {
        await defaultBffClient.patch('contributors', contributorId, {
          displayAlias: previousDisplayAlias ?? null,
        });
      } catch {
        failed = true;
      }
    }
    return failed;
  }
}
