import type { Role } from '@memorywell/ts-lib-domain';
import { canContribute, canManageCircle, canReviewFlags } from '@memorywell/ts-lib-domain';

export type NavIcon = 'dashboard' | 'timeline' | 'capture' | 'prompter' | 'review' | 'admin';

export interface NavItem {
  label: string;
  route: string;
  icon: NavIcon;
}

export const MOBILE_PRIMARY_COUNT = 3;

export const NAV_ICON_PATHS: Record<NavIcon, readonly string[]> = {
  dashboard: ['M3 3h8v8H3z', 'M13 3h8v8h-8z', 'M3 13h8v8H3z', 'M13 13h8v8h-8z'],
  timeline: ['M8 6h13', 'M8 12h13', 'M8 18h13', 'M3 6h.01', 'M3 12h.01', 'M3 18h.01'],
  capture: ['M12 5v14', 'M5 12h14'],
  prompter: ['M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z'],
  review: ['M9 11l3 3L22 4', 'M21 12v7a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h11'],
  admin: [
    'M17 21v-2a4 4 0 0 0-4-4H5a4 4 0 0 0-4 4v2',
    'M9 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8z',
    'M23 21v-2a4 4 0 0 0-3-3.87',
    'M16 3.13a4 4 0 0 1 0 7.75',
  ],
};

/**
 * Returns the navigation destinations permitted for a role. Recipients are
 * locked until their milestone and therefore receive no application links.
 */
export function navItemsForRole(role?: Role): NavItem[] {
  if (!role || role === 'Recipient') {
    return [];
  }
  const items: NavItem[] = [
    { label: 'Dashboard', route: '/dashboard', icon: 'dashboard' },
    { label: 'Timeline', route: '/timeline', icon: 'timeline' },
  ];
  if (canContribute(role)) {
    items.push(
      { label: 'Capture', route: '/capture', icon: 'capture' },
      { label: 'Prompter', route: '/chat', icon: 'prompter' },
    );
  }
  if (canReviewFlags(role)) {
    items.push({ label: 'Review', route: '/review', icon: 'review' });
  }
  if (canManageCircle(role)) {
    items.push({ label: 'Admin', route: '/admin', icon: 'admin' });
  }
  return items;
}
