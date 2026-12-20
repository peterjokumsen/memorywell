import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import {
  ApiError,
  defaultBffClient,
  friendlyMessageForStatus,
} from '@memorywell/ts-lib-api-client';
import type { ChildChronicle, Household, Memory, ReviewFlag } from '@memorywell/ts-lib-domain';
import { AuthService } from '@memorywell/web-lib-auth';
import { vi } from 'vitest';
import { DashboardComponent } from './dashboard.component';

describe('DashboardComponent', () => {
  let fixture: ComponentFixture<DashboardComponent>;
  let component: DashboardComponent;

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
  const pendingFlag = {
    id: 'f1',
    type: 'memory',
    reason: 'r',
    score: 1,
    authorAlias: 'a',
    contentPreview: 'p',
    status: 'pending',
    timestamp: 't',
  } as ReviewFlag;

  function mockClient(
    overrides: Partial<{
      households: Household[];
      chronicles: ChildChronicle[];
      flags: ReviewFlag[];
      memories: Memory[];
    }> = {},
  ): void {
    vi.spyOn(defaultBffClient, 'listHouseholds').mockResolvedValue(
      overrides.households ?? [household],
    );
    vi.spyOn(defaultBffClient, 'listChronicles').mockResolvedValue(
      overrides.chronicles ?? [chronicle],
    );
    vi.spyOn(defaultBffClient, 'listFlags').mockResolvedValue(overrides.flags ?? []);
    vi.spyOn(defaultBffClient, 'listMemories').mockResolvedValue(overrides.memories ?? [memory]);
  }

  async function render(): Promise<void> {
    fixture.detectChanges();
    await new Promise((resolve) => setTimeout(resolve));
    fixture.detectChanges();
  }

  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [DashboardComponent],
      providers: [provideRouter([])],
    }).compileComponents();
    fixture = TestBed.createComponent(DashboardComponent);
    component = fixture.componentInstance;
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  describe('component', () => {
    it('creates the dashboard component', () => {
      expect(component).toBeTruthy();
    });
  });

  describe('recent activity logic', () => {
    it('slices and sorts recent memories according to visibleCount', () => {
      component.allMemories.set([
        { ...memory, id: '1', date: '2026-01-02' },
        { ...memory, id: '2', date: '2026-01-01' },
      ]);
      component.visibleCount.set(1);
      expect(component.recentMemories()).toHaveLength(1);
      expect(component.recentMemories()[0].id).toBe('1');
      expect(component.hasMore()).toBe(true);
    });

    it('showMore increases visibleCount by page size', () => {
      component.visibleCount.set(5);
      component.showMore();
      expect(component.visibleCount()).toBe(10);
    });

    it('hasMore is false when all memories are visible', () => {
      component.allMemories.set([memory]);
      component.visibleCount.set(5);
      expect(component.hasMore()).toBe(false);
    });
  });

  describe('household loading', () => {
    it('loads households on init', async () => {
      mockClient();
      await component.ngOnInit();
      expect(defaultBffClient.listHouseholds).toHaveBeenCalled();
      expect(component.loading()).toBe(false);
    });

    it('loads chronicles and counts only pending reviews', async () => {
      mockClient({
        flags: [pendingFlag, { ...pendingFlag, id: 'f2', status: 'approved' }],
      });
      await component.loadHousehold('h1');
      expect(component.pendingReviews()).toBe(1);
      expect(component.session.chronicles()).toHaveLength(1);
    });

    it('does not count pending reviews for non-owners', async () => {
      TestBed.inject(AuthService).setCurrentRole('Full Contributor');
      mockClient({ flags: [pendingFlag] });
      await component.loadHousehold('h1');
      expect(component.pendingReviews()).toBe(0);
    });

    it('onHouseholdChange selects the household and reloads', async () => {
      mockClient();
      await component.onHouseholdChange('h2');
      expect(component.session.activeHouseholdId()).toBe('h2');
    });
  });

  describe('template', () => {
    it('hides the household selector when in a single household', async () => {
      mockClient();
      await render();
      expect(fixture.nativeElement.querySelector('mat-select')).toBeNull();
    });

    it('shows the household selector when in multiple households', async () => {
      mockClient({ households: [household, { id: 'h2', name: 'Other' }] });
      await render();
      expect(fixture.nativeElement.querySelector('mat-select')).not.toBeNull();
    });

    it('shows the pending reviews link for owners with pending flags', async () => {
      mockClient({ flags: [pendingFlag] });
      await render();
      expect(fixture.nativeElement.textContent).toContain('Pending reviews (1)');
    });

    it('hides the pending reviews link for non-owners', async () => {
      TestBed.inject(AuthService).setCurrentRole('Observer');
      mockClient({ flags: [pendingFlag] });
      await render();
      expect(fixture.nativeElement.textContent).not.toContain('Pending reviews');
    });

    it('renders the no-households empty state', async () => {
      mockClient({ households: [] });
      await render();
      expect(fixture.nativeElement.textContent).toContain('No households yet');
    });

    it('renders a chronicle card per chronicle', async () => {
      mockClient();
      await render();
      expect(fixture.nativeElement.querySelectorAll('mw-chronicle-card')).toHaveLength(1);
      expect(fixture.nativeElement.textContent).toContain('Child');
    });

    it('renders recent activity memories', async () => {
      mockClient();
      await render();
      expect(fixture.nativeElement.textContent).toContain('Nana');
      expect(fixture.nativeElement.textContent).toContain('First steps');
    });

    it('renders a friendly fallback and hides raw error text when loading fails', async () => {
      vi.spyOn(defaultBffClient, 'listHouseholds').mockRejectedValue(new Error('boom'));
      await render();
      const text = fixture.nativeElement.textContent;
      expect(text).toContain('We could not load your dashboard. Please try again.');
      expect(text).not.toContain('boom');
    });

    it('renders a friendly API error banner without status or path details', async () => {
      vi.spyOn(defaultBffClient, 'listHouseholds').mockRejectedValue(
        new ApiError(503, friendlyMessageForStatus(503), undefined, {
          path: '/api/households',
          technicalMessage: 'BFF request failed (503): /api/households',
        }),
      );
      await render();
      const text = fixture.nativeElement.textContent;
      expect(text).toContain('Something went wrong on our end. Please try again in a moment.');
      expect(text).not.toMatch(/BFF request failed|503|\/api\/households/);
    });
  });
});
