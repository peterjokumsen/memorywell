import { Injectable } from '@angular/core';
import { defaultBffClient, UserFacingError } from '@memorywell/ts-lib-api-client';
import { isValidAlias, type Memory } from '@memorywell/ts-lib-domain';

export interface MemorySavePayload {
  chronicleId: string;
  contributorId: string;
  alias: string;
  text: string;
  tags?: string[];
  isPrivate?: boolean;
}

/** Shared validated memory persistence used by capture and chat flows. */
@Injectable({ providedIn: 'root' })
export class MemorySaveService {
  async save(payload: MemorySavePayload): Promise<Memory> {
    const chronicleId = payload.chronicleId.trim();
    const contributorId = payload.contributorId.trim();
    const alias = payload.alias.trim();
    const text = payload.text.trim();
    if (!chronicleId) {
      throw new UserFacingError('Choose a chronicle before saving a memory.');
    }
    if (!contributorId) {
      throw new UserFacingError('Please sign in before saving a memory.');
    }
    if (!isValidAlias(alias) || !text) {
      throw new UserFacingError('Please enter a valid alias and memory text.');
    }
    return defaultBffClient.createMemory({
      chronicleId,
      contributorId,
      alias,
      text,
      tags: payload.tags?.length ? payload.tags : undefined,
      isPrivate: payload.isPrivate ? true : undefined,
    });
  }
}
