import { Injectable } from '@angular/core';
import { defaultBffClient, UserFacingError } from '@memorywell/ts-lib-api-client';
import type { ReviewFlag } from '@memorywell/ts-lib-domain';
import { ReviewFlagDocument } from './review-flag.model';

/** Applies an alias request through the single atomic BFF endpoint. */
@Injectable({ providedIn: 'root' })
export class ReviewQueueService {
  async applyAlias(flag: ReviewFlagDocument): Promise<ReviewFlag> {
    if (!flag.id) {
      throw new UserFacingError('Alias request is missing its flag id');
    }
    try {
      return await defaultBffClient.applyAlias(flag.id);
    } catch (err) {
      throw new UserFacingError('We could not apply this alias change. Please try again.', {
        cause: err,
      });
    }
  }
}
