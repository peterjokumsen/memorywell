import { canContribute, isOwnerRole, type Role } from '@memorywell/ts-lib-domain';

export interface ShellNavItem {
  path: string;
  label: string;
  icon: string;
  mobilePrimary: boolean;
}

export const NAV_ICON_PATHS = {
  dashboard: 'M3 13h8V3H3v10zm0 8h8v-6H3v6zm10 0h8V11h-8v10zm0-18v6h8V3h-8z',
  timeline:
    'M3 13h2v-2H3v2zm0 4h2v-2H3v2zm0-8h2V7H3v2zm4 4h14v-2H7v2zm0 4h14v-2H7v2zM7 7v2h14V7H7z',
  capture:
    'M3 17.25V21h3.75L17.81 9.94l-3.75-3.75L3 17.25zM20.71 7.04a1 1 0 0 0 0-1.41l-2.34-2.34a1 1 0 0 0-1.41 0l-1.83 1.83 3.75 3.75 1.83-1.83z',
  integrations:
    'M3.9 12c0-1.71 1.39-3.1 3.1-3.1h4V7H7c-2.76 0-5 2.24-5 5s2.24 5 5 5h4v-1.9H7c-1.71 0-3.1-1.39-3.1-3.1zM8 13h8v-2H8v2zm9-6h-4v1.9h4c1.71 0 3.1 1.39 3.1 3.1s-1.39 3.1-3.1 3.1h-4V17h4c2.76 0 5-2.24 5-5s-2.24-5-5-5z',
  review:
    'M12 2 4 5v6c0 5.55 3.84 10.74 8 12 4.16-1.26 8-6.45 8-12V5l-8-3zm-2 15-4-4 1.41-1.41L10 14.17l6.59-6.59L18 9l-8 8z',
  admin:
    'M16 11c1.66 0 2.99-1.34 2.99-3S17.66 5 16 5s-3 1.34-3 3 1.34 3 3 3zm-8 0c1.66 0 2.99-1.34 2.99-3S9.66 5 8 5 5 6.34 5 8s1.34 3 3 3zm0 2c-2.33 0-7 1.17-7 3.5V19h14v-2.5c0-2.33-4.67-3.5-7-3.5zm8 0c-.29 0-.62.02-.97.05 1.16.84 1.97 1.97 1.97 3.45V19h6v-2.5c0-2.33-4.67-3.5-7-3.5z',
  more: 'M6 10c-1.1 0-2 .9-2 2s.9 2 2 2 2-.9 2-2-.9-2-2-2zm12 0c-1.1 0-2 .9-2 2s.9 2 2 2 2-.9 2-2-.9-2-2-2zm-6 0c-1.1 0-2 .9-2 2s.9 2 2 2 2-.9 2-2-.9-2-2-2z',
} as const;

export const SHELL_NAV_ITEMS: readonly ShellNavItem[] = [
  { path: '/dashboard', label: 'Dashboard', icon: NAV_ICON_PATHS.dashboard, mobilePrimary: true },
  { path: '/timeline', label: 'Timeline', icon: NAV_ICON_PATHS.timeline, mobilePrimary: true },
  { path: '/capture', label: 'Capture', icon: NAV_ICON_PATHS.capture, mobilePrimary: true },
  {
    path: '/integrations',
    label: 'Connect AI',
    icon: NAV_ICON_PATHS.integrations,
    mobilePrimary: false,
  },
  { path: '/review', label: 'Review', icon: NAV_ICON_PATHS.review, mobilePrimary: false },
  { path: '/admin', label: 'Admin', icon: NAV_ICON_PATHS.admin, mobilePrimary: false },
];

const CONTRIBUTOR_PATHS = new Set(['/dashboard', '/timeline', '/capture', '/integrations']);
const OBSERVER_PATHS = new Set(['/dashboard', '/timeline']);

export function navigationForRole(role?: Role): ShellNavItem[] {
  if (isOwnerRole(role)) {
    return [...SHELL_NAV_ITEMS];
  }
  if (role === 'Recipient') {
    return [];
  }
  if (canContribute(role)) {
    return SHELL_NAV_ITEMS.filter((item) => CONTRIBUTOR_PATHS.has(item.path));
  }
  return SHELL_NAV_ITEMS.filter((item) => OBSERVER_PATHS.has(item.path));
}

export function mobilePrimaryItems(items: readonly ShellNavItem[]): ShellNavItem[] {
  return items.filter((item) => item.mobilePrimary);
}

export function overflowNavItems(items: readonly ShellNavItem[]): ShellNavItem[] {
  return items.filter((item) => !item.mobilePrimary);
}
