import { ComponentFixture, TestBed } from '@angular/core/testing';
import type { ChildChronicle, Contributor, Household, Invite } from '@memorywell/ts-lib-domain';
import { SessionContextService } from '@memorywell/web-lib-auth';
import { vi } from 'vitest';
import { AdminApiService } from './admin-api.service';
import { AdminDialogsService } from './admin-dialogs.service';
import { AdminComponent } from './admin.component';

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
    displayAlias: 'Grandma June',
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

  function buttonByText(label: string): HTMLButtonElement {
    const button = Array.from(
      fixture.nativeElement.querySelectorAll('button') as NodeListOf<HTMLButtonElement>,
    ).find((item) => item.textContent?.trim() === label);
    expect(button, `button "${label}"`).toBeDefined();
    return button as HTMLButtonElement;
  }

  function buttonByLabel(label: string): HTMLButtonElement {
    const button = fixture.nativeElement.querySelector(
      `button[aria-label="${label}"]`,
    ) as HTMLButtonElement | null;
    expect(button, `button aria-label "${label}"`).toBeDefined();
    return button as HTMLButtonElement;
  }

  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [AdminComponent],
      providers: [
        { provide: AdminApiService, useValue: createMockApi() },
        { provide: AdminDialogsService, useValue: createMockDialogs() },
      ],
    }).compileComponents();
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

  it('renders all administration cards and the active household selector', () => {
    session.setHouseholds([household]);
    session.selectHousehold('h1');
    component.store.chronicles.set([chronicle]);
    component.store.contributors.set([contributor]);
    component.store.invites.set([invite]);

    render();

    const text = fixture.nativeElement.textContent as string;
    expect(text).toContain('Circle & Administration');
    expect(text).toContain('Active household');
    expect(text).toContain('Households (1)');
    expect(text).toContain('Active');
    expect(text).toContain('Chronicles');
    expect(text).toContain('for Home');
    expect(text).toContain('Mila');
    expect(text).toContain('Grandma June');
    expect(text).toContain('June Hansen · Grandmother · Monthly');
    expect(text).toContain('Invitations (1)');
    expect(text).toContain('Cousin');
    expect(text).toContain('pending');
  });

  it('renders the loading state instead of the cards', () => {
    component.store.loading.set(true);

    render();

    expect(fixture.nativeElement.textContent).toContain('Loading administration');
    expect(fixture.nativeElement.querySelector('mw-households-card')).toBeNull();
  });

  it('renders feedback banners with the expected tone', () => {
    component.store.feedback.set({ message: 'Saved.', tone: 'success' });
    render();
    expect(fixture.nativeElement.querySelector('.mw-banner--success').textContent).toContain(
      'Saved.',
    );

    component.store.feedback.set({ message: 'Failed.', tone: 'error' });
    fixture.detectChanges();
    expect(fixture.nativeElement.querySelector('.mw-banner--error').textContent).toContain(
      'Failed.',
    );
  });

  it('wires card actions to the store', () => {
    session.setHouseholds([household, household2]);
    session.selectHousehold('h1');
    component.store.chronicles.set([chronicle]);
    component.store.contributors.set([contributor]);
    component.store.invites.set([invite]);
    const createHousehold = vi.spyOn(component.store, 'createHousehold').mockResolvedValue();
    const editHousehold = vi.spyOn(component.store, 'editHousehold').mockResolvedValue();
    const selectHousehold = vi.spyOn(component.store, 'selectHousehold').mockResolvedValue();
    const createChronicle = vi.spyOn(component.store, 'createChronicle').mockResolvedValue();
    const editChronicle = vi.spyOn(component.store, 'editChronicle').mockResolvedValue();
    const createContributor = vi.spyOn(component.store, 'createContributor').mockResolvedValue();
    const editContributor = vi.spyOn(component.store, 'editContributor').mockResolvedValue();
    const createInvitation = vi.spyOn(component.store, 'createInvitation').mockResolvedValue();
    const revokeInvitation = vi.spyOn(component.store, 'revokeInvitation').mockResolvedValue();

    render();

    buttonByText('New household').click();
    buttonByLabel('Edit household Home').click();
    buttonByLabel('Make Second Home active').click();
    buttonByText('New chronicle').click();
    buttonByLabel('Edit chronicle Mila').click();
    buttonByText('Add contributor').click();
    buttonByLabel('Edit contributor Grandma June').click();
    buttonByText('New invitation').click();
    buttonByLabel('Revoke invitation for Cousin').click();

    expect(createHousehold).toHaveBeenCalled();
    expect(editHousehold).toHaveBeenCalledWith(household);
    expect(selectHousehold).toHaveBeenCalledWith('h2');
    expect(createChronicle).toHaveBeenCalled();
    expect(editChronicle).toHaveBeenCalledWith(chronicle);
    expect(createContributor).toHaveBeenCalled();
    expect(editContributor).toHaveBeenCalledWith(contributor);
    expect(createInvitation).toHaveBeenCalled();
    expect(revokeInvitation).toHaveBeenCalledWith(invite);
  });
});
