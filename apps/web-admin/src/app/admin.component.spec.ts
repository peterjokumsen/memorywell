import { Component, input, output, type Type } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { MatSelect } from '@angular/material/select';
import { By } from '@angular/platform-browser';
import type { ChildChronicle, Contributor, Household, Invite } from '@memorywell/ts-lib-domain';
import { SessionContextService } from '@memorywell/web-lib-auth';
import { vi } from 'vitest';
import { AdminApiService } from './admin-api.service';
import { AdminDialogsService } from './admin-dialogs.service';
import { AdminComponent } from './admin.component';
import { ChroniclesCardComponent } from './components/chronicles-card.component';
import { ContributorsCardComponent } from './components/contributors-card.component';
import { HouseholdsCardComponent } from './components/households-card.component';
import { InvitationsCardComponent } from './components/invitations-card.component';

@Component({ selector: 'mw-households-card', standalone: true, template: '' })
class HouseholdsCardStubComponent {
  readonly households = input.required<Household[]>();
  readonly activeHouseholdId = input<string | null>(null);
  readonly busy = input(false);
  readonly selectHousehold = output<string>();
  readonly edit = output<Household>();
}

@Component({ selector: 'mw-chronicles-card', standalone: true, template: '' })
class ChroniclesCardStubComponent {
  readonly chronicles = input.required<ChildChronicle[]>();
  readonly activeHousehold = input<Household | null>(null);
  readonly busy = input(false);
  readonly create = output<void>();
  readonly edit = output<ChildChronicle>();
}

@Component({ selector: 'mw-contributors-card', standalone: true, template: '' })
class ContributorsCardStubComponent {
  readonly contributors = input.required<Contributor[]>();
  readonly activeChronicleId = input<string | null>(null);
  readonly hasActiveHousehold = input(false);
  readonly busy = input(false);
  readonly create = output<void>();
  readonly edit = output<Contributor>();
}

@Component({ selector: 'mw-invitations-card', standalone: true, template: '' })
class InvitationsCardStubComponent {
  readonly invites = input.required<Invite[]>();
  readonly hasActiveHousehold = input(false);
  readonly busy = input(false);
  readonly create = output<void>();
  readonly revoke = output<Invite>();
}

describe('AdminComponent', () => {
  let fixture: ComponentFixture<AdminComponent>;
  let component: AdminComponent;
  let session: SessionContextService;

  const household = { id: 'h1', name: 'Home' } as Household;
  const household2 = { id: 'h2', name: 'Second Home' } as Household;
  const chronicle = {
    id: 'c1',
    householdId: 'h1',
    name: 'Mila',
    age: '3 years',
    avatar: '',
    memoryCount: 2,
    lastActivity: '',
  } as ChildChronicle;
  const contributor = {
    id: 'p1',
    householdId: 'h1',
    name: 'June Hansen',
    canonicalRelation: 'Grandmother',
    displayAlias: { c1: 'Grandma June' },
    role: 'Owner',
    cadence: 'monthly',
  } as Contributor;
  const invite = {
    id: 'i1',
    householdId: 'h1',
    role: 'Full Contributor',
    canonicalRelation: 'Cousin',
    status: 'pending',
    expiresAt: '2027-01-01',
  } as Invite;

  function createMockApi() {
    return {
      listHouseholds: vi.fn().mockResolvedValue([household]),
      createHousehold: vi.fn(),
      updateHousehold: vi.fn(),
      listChronicles: vi.fn().mockResolvedValue([chronicle]),
      createChronicle: vi.fn(),
      updateChronicle: vi.fn(),
      listContributors: vi.fn().mockResolvedValue([contributor]),
      createContributor: vi.fn(),
      updateContributor: vi.fn(),
      listInvites: vi.fn().mockResolvedValue([invite]),
      createInvite: vi.fn(),
      updateInviteStatus: vi.fn(),
    };
  }

  function createMockDialogs() {
    return {
      openHouseholdDialog: vi.fn().mockResolvedValue(null),
      openChronicleDialog: vi.fn().mockResolvedValue(null),
      openContributorDialog: vi.fn().mockResolvedValue(null),
      openInviteDialog: vi.fn().mockResolvedValue(null),
    };
  }

  function render(): void {
    fixture.detectChanges();
  }

  function selectTab(index: number): void {
    const tabs = fixture.nativeElement.querySelectorAll('[role="tab"]') as NodeListOf<HTMLElement>;
    tabs[index]?.click();
    fixture.detectChanges();
  }

  function cardStub<T>(type: Type<T>): T {
    fixture.detectChanges();
    const debug = fixture.debugElement.query(By.directive(type));
    expect(debug, `${type.name} should render`).toBeTruthy();
    return debug.componentInstance as T;
  }

  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [AdminComponent],
      providers: [
        { provide: AdminApiService, useValue: createMockApi() },
        { provide: AdminDialogsService, useValue: createMockDialogs() },
      ],
    })
      .overrideComponent(AdminComponent, {
        remove: {
          imports: [
            HouseholdsCardComponent,
            ChroniclesCardComponent,
            ContributorsCardComponent,
            InvitationsCardComponent,
          ],
        },
        add: {
          imports: [
            HouseholdsCardStubComponent,
            ChroniclesCardStubComponent,
            ContributorsCardStubComponent,
            InvitationsCardStubComponent,
          ],
        },
      })
      .compileComponents();
    fixture = TestBed.createComponent(AdminComponent);
    component = fixture.componentInstance;
    session = TestBed.inject(SessionContextService);
    session.setHouseholds([]);
    session.setChronicles([]);
    session.selectHousehold(null);
    session.selectChronicle(null);
    vi.spyOn(component.store, 'init').mockResolvedValue();
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('initializes the store on init', async () => {
    await component.ngOnInit();

    expect(component.store.init).toHaveBeenCalled();
  });

  it('renders the header, active household selector, and feedback banner', () => {
    session.setHouseholds([household, household2]);
    session.selectHousehold('h2');
    component.store.feedback.set({ message: 'Saved.', tone: 'success' });

    render();

    const text = fixture.nativeElement.textContent as string;
    expect(text).toContain('Circle & Administration');
    expect(text).toContain('Manage households, chronicles, contributors, roles, and invitations.');
    expect(text).toContain('Active household');
    const select = fixture.debugElement.query(By.directive(MatSelect))
      .componentInstance as MatSelect;
    expect(select.value).toBe('h2');
    expect(fixture.nativeElement.querySelector('.mw-banner--success').textContent).toContain(
      'Saved.',
    );
  });

  it('renders error feedback banners', () => {
    component.store.feedback.set({ message: 'Failed.', tone: 'error' });

    render();

    expect(fixture.nativeElement.querySelector('.mw-banner--error').textContent).toContain(
      'Failed.',
    );
  });

  it('hides the active household selector when there are no households', () => {
    render();

    expect(fixture.debugElement.query(By.directive(MatSelect))).toBeNull();
  });

  it('delegates active household selection to the store', () => {
    session.setHouseholds([household, household2]);
    session.selectHousehold('h1');
    const selectHousehold = vi.spyOn(component.store, 'selectHousehold').mockResolvedValue();

    render();

    fixture.debugElement
      .query(By.directive(MatSelect))
      .triggerEventHandler('selectionChange', { value: 'h2' });

    expect(selectHousehold).toHaveBeenCalledWith('h2');
  });

  it('renders the loading state instead of the cards', () => {
    component.store.loading.set(true);

    render();

    expect(fixture.nativeElement.textContent).toContain('Loading administration');
    expect(fixture.debugElement.query(By.directive(HouseholdsCardStubComponent))).toBeNull();
    expect(fixture.debugElement.query(By.directive(ChroniclesCardStubComponent))).toBeNull();
    expect(fixture.debugElement.query(By.directive(ContributorsCardStubComponent))).toBeNull();
    expect(fixture.debugElement.query(By.directive(InvitationsCardStubComponent))).toBeNull();
  });

  it('passes store state into the card inputs', () => {
    session.setHouseholds([household, household2]);
    session.selectHousehold('h1');
    component.store.chronicles.set([chronicle]);
    component.store.contributors.set([contributor]);
    component.store.invites.set([invite]);
    component.store.busy.set(true);

    render();

    selectTab(0);
    const householdsCard = cardStub(HouseholdsCardStubComponent);
    expect(householdsCard.households()).toEqual([household, household2]);
    expect(householdsCard.activeHouseholdId()).toBe('h1');
    expect(householdsCard.busy()).toBe(true);

    selectTab(1);
    const chroniclesCard = cardStub(ChroniclesCardStubComponent);
    expect(chroniclesCard.chronicles()).toEqual([chronicle]);
    expect(chroniclesCard.activeHousehold()).toEqual(household);
    expect(chroniclesCard.busy()).toBe(true);

    selectTab(2);
    const contributorsCard = cardStub(ContributorsCardStubComponent);
    expect(contributorsCard.contributors()).toEqual([contributor]);
    expect(contributorsCard.hasActiveHousehold()).toBe(true);
    expect(contributorsCard.busy()).toBe(true);

    selectTab(3);
    const invitationsCard = cardStub(InvitationsCardStubComponent);
    expect(invitationsCard.invites()).toEqual([invite]);
    expect(invitationsCard.hasActiveHousehold()).toBe(true);
    expect(invitationsCard.busy()).toBe(true);
  });

  it('wires card outputs to store actions', () => {
    const editHousehold = vi.spyOn(component.store, 'editHousehold').mockResolvedValue();
    const selectHousehold = vi.spyOn(component.store, 'selectHousehold').mockResolvedValue();
    const createChronicle = vi.spyOn(component.store, 'createChronicle').mockResolvedValue();
    const editChronicle = vi.spyOn(component.store, 'editChronicle').mockResolvedValue();
    const createContributor = vi.spyOn(component.store, 'createContributor').mockResolvedValue();
    const editContributor = vi.spyOn(component.store, 'editContributor').mockResolvedValue();
    const createInvitation = vi.spyOn(component.store, 'createInvitation').mockResolvedValue();
    const revokeInvitation = vi.spyOn(component.store, 'revokeInvitation').mockResolvedValue();

    render();

    selectTab(0);
    const householdsCard = cardStub(HouseholdsCardStubComponent);
    householdsCard.selectHousehold.emit('h2');
    householdsCard.edit.emit(household);

    selectTab(1);
    const chroniclesCard = cardStub(ChroniclesCardStubComponent);
    chroniclesCard.create.emit();
    chroniclesCard.edit.emit(chronicle);

    selectTab(2);
    const contributorsCard = cardStub(ContributorsCardStubComponent);
    contributorsCard.create.emit();
    contributorsCard.edit.emit(contributor);

    selectTab(3);
    const invitationsCard = cardStub(InvitationsCardStubComponent);
    invitationsCard.create.emit();
    invitationsCard.revoke.emit(invite);

    expect(selectHousehold).toHaveBeenCalledWith('h2');
    expect(editHousehold).toHaveBeenCalledWith(household);
    expect(createChronicle).toHaveBeenCalled();
    expect(editChronicle).toHaveBeenCalledWith(chronicle);
    expect(createContributor).toHaveBeenCalled();
    expect(editContributor).toHaveBeenCalledWith(contributor);
    expect(createInvitation).toHaveBeenCalled();
    expect(revokeInvitation).toHaveBeenCalledWith(invite);
  });
});
