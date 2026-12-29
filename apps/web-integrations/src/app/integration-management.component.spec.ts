import { ComponentFixture, TestBed } from '@angular/core/testing';
import { defaultBffClient } from '@memorywell/ts-lib-api-client';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { IntegrationManagementComponent } from './integration-management.component';

const GRANT = {
  id: 'grant-1',
  householdId: 'h1',
  chronicleId: 'c1',
  scopes: ['memory.read', 'memory.write'],
  clientId: 'ai-client-1',
  status: 'active' as const,
  createdAt: '2026-12-29T10:00:00Z',
  revokedAt: null,
  expiresAt: null,
};

describe('IntegrationManagementComponent', () => {
  let fixture: ComponentFixture<IntegrationManagementComponent>;
  let component: IntegrationManagementComponent;

  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [IntegrationManagementComponent],
    }).compileComponents();
    vi.spyOn(defaultBffClient, 'listIntegrationGrants').mockResolvedValue({
      grants: [GRANT],
      availableScopes: ['memory.read', 'memory.write', 'media.read', 'transcript.write'],
      availableClients: ['ai-client-1'],
    });
    vi.spyOn(defaultBffClient, 'listHouseholds').mockResolvedValue([{ id: 'h1', name: 'Family' }]);
    vi.spyOn(defaultBffClient, 'listChronicles').mockResolvedValue([
      {
        id: 'c1',
        householdId: 'h1',
        name: 'Mila',
        age: '3 years',
        avatar: '',
        memoryCount: 1,
        lastActivity: 'today',
      },
    ]);
    fixture = TestBed.createComponent(IntegrationManagementComponent);
    component = fixture.componentInstance;
    fixture.detectChanges();
    await fixture.whenStable();
    await new Promise((resolve) => setTimeout(resolve, 0));
    fixture.detectChanges();
  });

  it('shows existing grants, scopes and revoke controls without displaying tokens', () => {
    const text = fixture.nativeElement.textContent as string;
    expect(text).toContain('Connect your AI');
    expect(text).toContain('Mila');
    expect(text).toContain('Verified client: ai-client-1');
    expect(text).toContain('Read memories');
    expect(text).not.toContain('access_token');
    expect(fixture.nativeElement.querySelector('input[name="clientId"]')).toBeNull();
    expect(fixture.nativeElement.querySelector('.grant-item button')?.textContent).toContain(
      'Revoke',
    );
  });

  it('creates a grant with selected chronicle and scopes and clears the form', async () => {
    const create = vi
      .spyOn(defaultBffClient, 'createIntegrationGrant')
      .mockResolvedValue({ ...GRANT, id: 'grant-2' });
    component.toggleScope('memory.read', true);
    component.toggleScope('media.read', true);
    await component.createGrant();
    expect(create).toHaveBeenCalledWith({
      chronicleId: 'c1',
      scopes: ['memory.read', 'media.read'],
      clientId: 'ai-client-1',
    });
    expect(component.statusMessage()).toContain('AI connection granted');
    expect(component.selectedScopes().size).toBe(0);
  });

  it('revokes a grant and reports errors safely', async () => {
    const revoke = vi
      .spyOn(defaultBffClient, 'revokeIntegrationGrant')
      .mockRejectedValue(new Error('BFF request failed (503): /api/v1/grants/grant-1/revoke'));
    await component.revokeGrant(GRANT);
    expect(revoke).toHaveBeenCalledWith('grant-1');
    expect(component.statusMessage()).not.toContain('/api/');
    expect(component.statusTone()).toBe('error');
    const success = vi
      .spyOn(defaultBffClient, 'revokeIntegrationGrant')
      .mockResolvedValue({ ...GRANT, status: 'revoked' });
    await component.revokeGrant(GRANT);
    expect(success).toHaveBeenCalled();
    expect(component.statusMessage()).toContain('revoked');
  });
});

describe('IntegrationManagementComponent edge states', () => {
  async function create(): Promise<{
    fixture: ComponentFixture<IntegrationManagementComponent>;
    component: IntegrationManagementComponent;
  }> {
    await TestBed.configureTestingModule({
      imports: [IntegrationManagementComponent],
    }).compileComponents();
    const fixture = TestBed.createComponent(IntegrationManagementComponent);
    return { fixture, component: fixture.componentInstance };
  }

  it('shows retryable load errors, empty chronicles and resets stale selections', async () => {
    const listGrants = vi.spyOn(defaultBffClient, 'listIntegrationGrants');
    vi.spyOn(defaultBffClient, 'listHouseholds').mockResolvedValue([{ id: 'h1', name: 'Family' }]);
    vi.spyOn(defaultBffClient, 'listChronicles').mockResolvedValue([
      {
        id: 'c1',
        householdId: 'h1',
        name: 'Mila',
        age: '3 years',
        avatar: '',
        memoryCount: 1,
        lastActivity: 'today',
      },
    ]);
    listGrants.mockRejectedValueOnce(new Error('offline'));
    const { fixture, component } = await create();
    fixture.detectChanges();
    await fixture.whenStable();
    await new Promise((resolve) => setTimeout(resolve, 0));
    fixture.detectChanges();
    expect(component.loadError()).toContain('could not load');
    expect(fixture.nativeElement.textContent).toContain('Connections unavailable');

    listGrants.mockResolvedValue({
      grants: [],
      availableScopes: ['memory.read'],
    });
    const retry = fixture.nativeElement.querySelector('mw-error-state button') as HTMLButtonElement;
    retry.click();
    await fixture.whenStable();
    await new Promise((resolve) => setTimeout(resolve, 0));
    fixture.detectChanges();
    expect(component.loadError()).toBeNull();

    component.chronicleId = 'stale';
    vi.spyOn(defaultBffClient, 'listChronicles').mockResolvedValueOnce([]);
    await component.load();
    fixture.detectChanges();
    expect(component.chronicleId).toBe('');
    expect(fixture.nativeElement.textContent).toContain('No chronicle available');
  });

  it('shows revoked and expired grants without allowing revoke again', async () => {
    vi.spyOn(defaultBffClient, 'listIntegrationGrants').mockResolvedValue({
      grants: [
        {
          ...GRANT,
          id: 'revoked-1',
          status: 'revoked',
          revokedAt: '2026-12-29T11:00:00Z',
        },
        { ...GRANT, id: 'expired-1', expiresAt: '2020-01-01T00:00:00Z' },
      ],
      availableScopes: ['memory.read'],
      availableClients: [],
    });
    vi.spyOn(defaultBffClient, 'listHouseholds').mockResolvedValue([{ id: 'h1', name: 'Family' }]);
    vi.spyOn(defaultBffClient, 'listChronicles').mockResolvedValue([
      {
        id: 'c1',
        householdId: 'h1',
        name: 'Mila',
        age: '3 years',
        avatar: '',
        memoryCount: 1,
        lastActivity: 'today',
      },
    ]);
    const { fixture, component } = await create();
    fixture.detectChanges();
    await fixture.whenStable();
    await new Promise((resolve) => setTimeout(resolve, 0));
    fixture.detectChanges();
    const text = fixture.nativeElement.textContent as string;
    expect(text).toContain('Revoked at 2026-12-29T11:00:00Z');
    expect(text).toContain('Expired');
    expect(component.activeGrants()).toEqual([]);
    const buttons = fixture.nativeElement.querySelectorAll(
      '.grant-item button',
    ) as NodeListOf<HTMLButtonElement>;
    expect([...buttons].every((button) => button.disabled)).toBe(true);
  });

  it('handles checkbox/revoke template actions and create failures', async () => {
    vi.spyOn(defaultBffClient, 'listIntegrationGrants').mockResolvedValue({
      grants: [GRANT],
      availableScopes: ['memory.read', 'memory.write'],
    });
    vi.spyOn(defaultBffClient, 'listHouseholds').mockResolvedValue([{ id: 'h1', name: 'Family' }]);
    vi.spyOn(defaultBffClient, 'listChronicles').mockResolvedValue([
      {
        id: 'c1',
        householdId: 'h1',
        name: 'Mila',
        age: '3 years',
        avatar: '',
        memoryCount: 1,
        lastActivity: 'today',
      },
    ]);
    const { fixture, component } = await create();
    fixture.detectChanges();
    await fixture.whenStable();
    await new Promise((resolve) => setTimeout(resolve, 0));
    fixture.detectChanges();

    const checkbox = fixture.nativeElement.querySelector('mat-checkbox input') as HTMLInputElement;
    checkbox.click();
    fixture.detectChanges();
    expect(component.isSelected('memory.read')).toBe(true);
    checkbox.click();
    fixture.detectChanges();
    expect(component.isSelected('memory.read')).toBe(false);

    vi.spyOn(defaultBffClient, 'createIntegrationGrant').mockRejectedValue(
      new Error('BFF request failed (503): /api/v1/grants'),
    );
    component.toggleScope('memory.read', true);
    await component.createGrant();
    expect(component.statusTone()).toBe('error');
    expect(component.statusMessage()).not.toContain('/api/');

    vi.spyOn(defaultBffClient, 'revokeIntegrationGrant').mockResolvedValue({
      ...GRANT,
      status: 'revoked',
    });
    const revoke = fixture.nativeElement.querySelector('.grant-item button') as HTMLButtonElement;
    revoke.click();
    await fixture.whenStable();
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(component.statusMessage()).toContain('revoked');
  });
});
