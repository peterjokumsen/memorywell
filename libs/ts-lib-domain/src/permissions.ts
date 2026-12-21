import type { Role } from './models';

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
