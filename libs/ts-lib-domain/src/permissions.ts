import type { Memory, Role } from './models';

export function isOwnerRole(role?: Role): boolean {
  return role === 'Owner';
}

export function isRecipientRole(role?: Role): boolean {
  return role === 'Recipient';
}

export function canContribute(role?: Role): boolean {
  return role === 'Owner' || role === 'Full Contributor';
}

export function canReviewFlags(role?: Role): boolean {
  return isOwnerRole(role);
}

export function canManageCircle(role?: Role): boolean {
  return isOwnerRole(role);
}

export function canViewMemory(
  memory: Pick<Memory, 'contributorId' | 'isPrivate'>,
  role?: Role,
  userId?: string,
): boolean {
  switch (role) {
    case 'Owner':
      return true;
    case 'Full Contributor':
      return !!userId && memory.contributorId === userId;
    case 'Observer':
      return !memory.isPrivate;
    default:
      return false;
  }
}

export function filterVisibleMemories<T extends Pick<Memory, 'contributorId' | 'isPrivate'>>(
  memories: readonly T[],
  role?: Role,
  userId?: string,
): T[] {
  return memories.filter((memory) => canViewMemory(memory, role, userId));
}
