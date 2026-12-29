import { describe, expect, it } from 'vitest';
import { mobilePrimaryItems, navigationForRole, overflowNavItems } from './navigation';

describe('shell navigation model', () => {
  it('shows every destination to Owners, including review and admin', () => {
    const labels = navigationForRole('Owner').map((item) => item.label);
    expect(labels).toEqual(['Dashboard', 'Timeline', 'Capture', 'Connect AI', 'Review', 'Admin']);
  });

  it('limits Full Contributors to chronicle and contribution destinations', () => {
    const labels = navigationForRole('Full Contributor').map((item) => item.label);
    expect(labels).toEqual(['Dashboard', 'Timeline', 'Capture', 'Connect AI']);
  });

  it('limits Observers to read-only chronicle destinations', () => {
    const labels = navigationForRole('Observer').map((item) => item.label);
    expect(labels).toEqual(['Dashboard', 'Timeline']);
  });

  it('withholds navigation from locked Recipients', () => {
    expect(navigationForRole('Recipient')).toEqual([]);
  });

  it('uses least privilege for an authenticated principal without a role', () => {
    const labels = navigationForRole(undefined).map((item) => item.label);
    expect(labels).toEqual(['Dashboard', 'Timeline']);
  });

  it('splits mobile primary destinations from overflow destinations', () => {
    const ownerItems = navigationForRole('Owner');
    expect(mobilePrimaryItems(ownerItems).map((item) => item.label)).toEqual([
      'Dashboard',
      'Timeline',
      'Capture',
    ]);
    expect(overflowNavItems(ownerItems).map((item) => item.label)).toEqual([
      'Connect AI',
      'Review',
      'Admin',
    ]);
    expect(overflowNavItems(navigationForRole('Observer'))).toEqual([]);
  });
});
