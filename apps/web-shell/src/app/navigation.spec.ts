import { describe, expect, it } from 'vitest';
import { navItemsForRole } from './navigation';

const labels = (role: Parameters<typeof navItemsForRole>[0]) =>
  navItemsForRole(role).map((item) => item.label);

describe('navItemsForRole', () => {
  it('gives guests no application navigation', () => {
    expect(navItemsForRole(undefined)).toEqual([]);
  });

  it('gives owners every destination', () => {
    expect(labels('Owner')).toEqual([
      'Dashboard',
      'Timeline',
      'Capture',
      'Prompter',
      'Review',
      'Admin',
    ]);
  });

  it('gives full contributors contribution routes without review or admin', () => {
    expect(labels('Full Contributor')).toEqual(['Dashboard', 'Timeline', 'Capture', 'Prompter']);
  });

  it('gives observers read-only routes', () => {
    expect(labels('Observer')).toEqual(['Dashboard', 'Timeline']);
  });

  it('locks recipients out of application routes', () => {
    expect(navItemsForRole('Recipient')).toEqual([]);
  });
});
