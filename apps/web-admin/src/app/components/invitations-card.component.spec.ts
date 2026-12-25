import { ComponentFixture, TestBed } from '@angular/core/testing';
import type { Invite } from '@memorywell/ts-lib-domain';
import { vi } from 'vitest';
import { InvitationsCardComponent } from './invitations-card.component';

describe('InvitationsCardComponent', () => {
  let fixture: ComponentFixture<InvitationsCardComponent>;
  let component: InvitationsCardComponent;

  const invite = {
    id: 'i1',
    householdId: 'h1',
    role: 'Full Contributor',
    canonicalRelation: 'Cousin',
    displayAlias: 'Cousin Bea',
    status: 'pending',
    expiresAt: '2027-01-01',
  } as Invite;

  function render(
    inputs: {
      invites?: Invite[];
      hasActiveHousehold?: boolean;
      busy?: boolean;
    } = {},
  ): void {
    fixture.componentRef.setInput('invites', inputs.invites ?? [invite]);
    fixture.componentRef.setInput('hasActiveHousehold', inputs.hasActiveHousehold ?? true);
    fixture.componentRef.setInput('busy', inputs.busy ?? false);
    fixture.detectChanges();
  }

  function buttonByText(label: string): HTMLButtonElement {
    const button = Array.from(
      fixture.nativeElement.querySelectorAll('button') as NodeListOf<HTMLButtonElement>,
    ).find((item) => item.textContent?.trim() === label);
    expect(button, `button "${label}"`).toBeDefined();
    return button as HTMLButtonElement;
  }

  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [InvitationsCardComponent],
    }).compileComponents();
    fixture = TestBed.createComponent(InvitationsCardComponent);
    component = fixture.componentInstance;
  });

  it('renders invitation details, status, and pending revoke action', () => {
    render();

    const text = fixture.nativeElement.textContent as string;
    expect(text).toContain('Invitations (1)');
    expect(text).toContain('Cousin');
    expect(text).toContain('Full Contributor');
    expect(text).toContain('Pending');
    expect(text).toContain('Cousin Bea');
    expect(text).toContain('Expires Jan 1, 2027');
    expect(
      fixture.nativeElement.querySelector('button[aria-label="Revoke invitation for Cousin"]'),
    ).not.toBeNull();
  });

  it('shows no expiry text and hides revoke for non-pending invitations', () => {
    render({
      invites: [
        { ...invite, id: 'i2', status: 'claimed', expiresAt: undefined, displayAlias: undefined },
      ],
    });

    const text = fixture.nativeElement.textContent as string;
    expect(text).toContain('No expiry set');
    expect(text).toContain('Claimed');
    expect(text).not.toContain('Revoke');
  });

  it('shows a prompt and disables creation when no household is active', () => {
    render({ hasActiveHousehold: false, invites: [] });

    const text = fixture.nativeElement.textContent as string;
    expect(text).toContain('Select or create a household to manage invitations.');
    expect(buttonByText('New invitation').disabled).toBe(true);
  });

  it('renders the empty state for an active household without invitations', () => {
    render({ invites: [] });

    expect(fixture.nativeElement.textContent).toContain(
      'Create an invitation to welcome a contributor to this household.',
    );
  });

  it('emits create and revoke events', () => {
    const created = vi.fn();
    const revoked = vi.fn();
    component.create.subscribe(created);
    component.revoke.subscribe(revoked);
    render();

    buttonByText('New invitation').click();
    fixture.nativeElement
      .querySelector('button[aria-label="Revoke invitation for Cousin"]')
      .click();

    expect(created).toHaveBeenCalled();
    expect(revoked).toHaveBeenCalledWith(invite);
  });

  it('disables actions while busy', () => {
    render({ busy: true });

    expect(buttonByText('New invitation').disabled).toBe(true);
    expect(
      (
        fixture.nativeElement.querySelector(
          'button[aria-label="Revoke invitation for Cousin"]',
        ) as HTMLButtonElement
      ).disabled,
    ).toBe(true);
  });
});
