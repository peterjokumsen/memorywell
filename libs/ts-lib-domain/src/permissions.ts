import type { Role } from "./models";

export function isOwnerRole(role: Role | string | undefined | null): boolean {
  return role === "Owner";
}

export function canContribute(role: Role | string | undefined | null): boolean {
  return role === "Owner" || role === "Full Contributor";
}

export function canReviewFlags(role: Role | string | undefined | null): boolean {
  return isOwnerRole(role);
}

export function canManageCircle(role: Role | string | undefined | null): boolean {
  return isOwnerRole(role);
}
