import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import type { ChildChronicle, Household, Memory, Role } from '@memorywell/ts-lib-domain';
import {
  AuthService,
  SessionContextService,
  createSessionResponse,
  sessionFetch,
} from '@memorywell/web-lib-auth';
import { vi } from 'vitest';
import { DashboardApiService } from './dashboard-api.service';
import { DashboardComponent } from './dashboard.component';
import { HouseholdOverviewService } from './household-overview.service';

describe('DashboardComponent', () => {
  let fixture: ComponentFixture<DashboardComponent>;
  let component: DashboardComponent;
  let session: SessionContextService;
  let auth: AuthService;
  let overview: { load: ReturnType<typeof vi.fn> };

  const household = { id: 'h1', name: 'Home' } as Household;
  const chronicle = {
    id: 'c1',
    name: 'Child',
    age: '5',
    avatar: '',
    memoryCount: 1,
    lastActivity: 'today',
  } as ChildChronicle;
  const memory = {
    id: 'm1',
    chronicleId: 'c1',
    authorName: 'A',
    authorAlias: 'Nana',
    authorRelation: 'x',
    date: '2026-01-02',
    text: 'First steps',
  } as Memory;

  function createMockApi() {
    return {
      listHouseholds: vi.fn().mockResolvedValue([household]),
      createHousehold: vi.fn(),
      listChronicles: vi.fn().mockResolvedValue([chronicle]),
      createChronicle: vi.fn(),
      listFlags: vi.fn().mockResolvedValue([]),
      listMemories: vi.fn().mockResolvedValue([memory]),
    };
  }

  function render(): void {
    fixture.detectChanges();
  }

  async function setRole(role: Role): Promise<void> {
    await auth.loadSession(
      sessionFetch(createSessionResponse({ role, householdId: 'h1', contributorId: 'c1' })),
    );
  }

  beforeEach(async () => {
    overview = {
      load: vi.fn().mockResolvedValue({
        chronicles: [chronicle],
        pendingReviews: 0,
        memories: [memory],
      }),
    };
    await TestBed.configureTestingModule({
      imports: [DashboardComponent],
      providers: [
        provideRouter([]),
        { provide: DashboardApiService, useValue: createMockApi() },
        { provide: HouseholdOverviewService, useValue: overview },
      ],
    }).compileComponents();
    fixture = TestBed.createComponent(DashboardComponent);
    component = fixture.componentInstance;
    session = TestBed.inject(SessionContextService);
    auth = TestBed.inject(AuthService);
    session.setHouseholds([]);
    session.setChronicles([]);
    session.selectHousehold(null);
    session.selectChronicle(null);
    await setRole('Owner');
    vi.spyOn(component.store, 'init').mockResolvedValue();
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('hides the household selector when in a single household', () => {
    session.setHouseholds([household]);

    render();

    expect(fixture.nativeElement.querySelector('mat-select')).toBeNull();
  });

  it('shows the household selector when in multiple households', () => {
    session.setHouseholds([household, { id: 'h2', name: 'Other' }]);

    render();

    expect(fixture.nativeElement.querySelector('mat-select')).not.toBeNull();
  });

  it('shows child context on recent moments and removes duplicate Prompter actions', async () => {
    overview.load.mockResolvedValue({
      chronicles: [
        chronicle,
        {
          ...chronicle,
          id: 'c2',
          name: 'Theo',
        },
      ],
      pendingReviews: 0,
      memories: [memory, { ...memory, id: 'm2', chronicleId: 'c2', text: 'For Theo' }],
    });
    session.setHouseholds([household]);
    await component.store.loadHousehold('h1');

    render();

    const cards = fixture.nativeElement.querySelectorAll('mw-chronicle-card');
    expect(cards).toHaveLength(2);
    for (const card of Array.from(cards as NodeListOf<HTMLElement>)) {
      expect(card.textContent).not.toContain('Ask Prompter');
    }
    const feedCards = fixture.nativeElement.querySelectorAll(
      'mw-recent-activity-feed mw-memory-card',
    ) as NodeListOf<HTMLElement>;
    expect(feedCards[0].textContent).toContain('For Child');
    expect(feedCards[1].textContent).toContain('For Theo');
    expect(
      fixture.nativeElement.querySelectorAll('mw-recent-activity-feed a[href="/chat"]'),
    ).toHaveLength(1);
  });

  it('uses a contextual privacy menu in recent moments', async () => {
    session.setHouseholds([household]);
    await component.store.loadHousehold('h1');
    render();

    expect(fixture.nativeElement.querySelector('.mw-memory-card__privacy')).toBeNull();
    expect(fixture.nativeElement.querySelector('.mw-memory-card__privacy-menu')).not.toBeNull();
    expect(fixture.nativeElement.querySelector('mw-recent-activity-feed').textContent).toContain(
      'For Child',
    );
  });

  it('renders the household, chronicle card, recent activity, and pending reviews link', async () => {
    overview.load.mockResolvedValue({
      chronicles: [chronicle],
      pendingReviews: 1,
      memories: [memory],
    });
    session.setHouseholds([household]);
    await component.store.loadHousehold('h1');

    render();

    const text = fixture.nativeElement.textContent as string;
    expect(text).toContain('Your Family');
    expect(text).toContain('Home');
    expect(fixture.nativeElement.querySelectorAll('mw-chronicle-card')).toHaveLength(1);
    expect(text).toContain('Child');
    expect(text).toContain('Recent moments');
    expect(text).toContain('Jan 2, 2026');
    expect(text).toContain('Pending reviews (1)');
    expect(text).toContain('Nana');
    expect(text).toContain('First steps');
  });

  it('hides the pending reviews link for non-owners', async () => {
    await setRole('Observer');
    overview.load.mockResolvedValue({
      chronicles: [chronicle],
      pendingReviews: 1,
      memories: [memory],
    });
    session.setHouseholds([household]);
    await component.store.loadHousehold('h1');

    render();

    expect(fixture.nativeElement.textContent).not.toContain('Pending reviews');
  });

  it('respects role permissions for dashboard actions', async () => {
    await setRole('Observer');
    session.setHouseholds([household]);
    session.setChronicles([chronicle]);
    render();
    let text = fixture.nativeElement.textContent as string;
    expect(text).not.toContain('Capture Memory');
    expect(text).not.toContain('New household');
    expect(text).not.toContain('New chronicle');
    expect(fixture.nativeElement.textContent).not.toContain('Ask Prompter');

    await setRole('Full Contributor');
    session.setHouseholds([household]);
    session.setChronicles([chronicle]);
    fixture.detectChanges();
    text = fixture.nativeElement.textContent as string;
    expect(text).toContain('Capture Memory');
    expect(text).toContain('Ask Prompter');
    expect(text).not.toContain('New household');
    expect(text).not.toContain('New chronicle');
  });

  it('renders the recent activity error with retry when memory loading fails', async () => {
    session.setHouseholds([household]);
    overview.load.mockResolvedValue({
      chronicles: [chronicle],
      pendingReviews: 0,
      memories: [],
      memoriesUnavailable: true,
    });
    await component.store.loadHousehold('h1');
    const retry = vi.spyOn(component.store, 'reloadActivity').mockResolvedValue();

    render();

    const activity = fixture.nativeElement.querySelector('mw-recent-activity-feed') as HTMLElement;
    expect(activity.querySelector('.mw-error-state')?.textContent).toContain(
      'Recent activity unavailable',
    );
    expect(activity.querySelector('.mw-empty-state')).toBeNull();
    expect(activity.querySelector('.mw-error-state[role="alert"]')).not.toBeNull();
    (activity.querySelector('.mw-error-state button') as HTMLButtonElement).click();
    expect(retry).toHaveBeenCalledTimes(1);
  });

  it('renders a guided no-household state with permitted invite and refresh actions', () => {
    render();

    const text = fixture.nativeElement.textContent as string;
    expect(text).toContain('No household linked yet');
    expect(text).toContain('Claim an invitation');
    expect(text).toContain('Refresh session');
    expect(text).not.toContain('Create household');
    expect(text).not.toContain('New household');
    expect(fixture.nativeElement.querySelector('a[href="/invite"]')).not.toBeNull();
  });

  it('refreshes the session from the no-household guidance', () => {
    const refresh = vi.spyOn(component.store, 'refreshSession').mockResolvedValue();
    render();
    const button = Array.from(
      fixture.nativeElement.querySelectorAll('button') as NodeListOf<HTMLButtonElement>,
    ).find((candidate) => candidate.textContent?.trim() === 'Refresh session');
    expect(button).toBeDefined();
    button?.click();
    expect(refresh).toHaveBeenCalledTimes(1);
  });

  it('renders the no-chronicles empty state with inline create action', () => {
    session.setHouseholds([household]);

    render();

    const text = fixture.nativeElement.textContent as string;
    expect(text).toContain('No chronicles yet');
    expect(text).toContain('Create chronicle');
    expect(text).not.toContain('Capture Memory');
  });

  it('offers an empty-memory capture action only to contributors', async () => {
    await setRole('Observer');
    session.setHouseholds([household]);
    overview.load.mockResolvedValue({
      chronicles: [chronicle],
      pendingReviews: 0,
      memories: [],
    });

    await component.store.loadHousehold('h1');
    render();
    const activity = fixture.nativeElement.querySelector('mw-recent-activity-feed') as HTMLElement;
    expect(activity.querySelector('.mw-empty-actions a')).toBeNull();

    await setRole('Full Contributor');
    session.setHouseholds([household]);
    await component.store.loadHousehold('h1');
    fixture.detectChanges();
    expect(activity.querySelector('.mw-empty-actions a')).not.toBeNull();
  });

  it('offers header create actions', () => {
    session.setHouseholds([household]);

    render();

    const text = fixture.nativeElement.textContent as string;
    expect(text).not.toContain('New household');
    expect(text).toContain('New chronicle');
  });

  it('renders a feedback banner with its tone', () => {
    component.store.feedback.set({
      message: 'We could not load your dashboard. Please try again.',
      tone: 'error',
    });

    render();

    expect(fixture.nativeElement.querySelector('.mw-banner--error').textContent).toContain(
      'We could not load your dashboard. Please try again.',
    );
  });

  it('renders a distinct error state with retry for dashboard load failures', () => {
    component.store.loadError.set('We could not load your dashboard. Please try again.');
    render();

    const element = fixture.nativeElement as HTMLElement;
    expect(element.querySelector('.mw-error-state')?.textContent).toContain(
      'Dashboard unavailable',
    );
    expect(element.querySelector('.mw-empty-state')).toBeNull();
    expect(element.querySelector('mw-error-state button')).not.toBeNull();
  });

  it('renders a shared loading state while loading', () => {
    component.store.loading.set(true);
    render();

    expect(fixture.nativeElement.querySelector('mw-loading-state')?.textContent).toContain(
      'Loading dashboard',
    );
  });
});
