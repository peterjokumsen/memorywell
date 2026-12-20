import { ComponentFixture, TestBed } from '@angular/core/testing';
import { MatDialog } from '@angular/material/dialog';
import { provideRouter } from '@angular/router';
import {
  ApiError,
  defaultBffClient,
  friendlyMessageForStatus,
} from '@memorywell/ts-lib-api-client';
import type { ChildChronicle, Household, Memory, ReviewFlag } from '@memorywell/ts-lib-domain';
import { AuthService } from '@memorywell/web-lib-auth';
import { of } from 'rxjs';
import { vi } from 'vitest';
import { DashboardComponent } from './dashboard.component';

describe('DashboardComponent', () => {
  let fixture: ComponentFixture<DashboardComponent>;
  let component: DashboardComponent;
  let dialog: MatDialog;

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

  function mockDialogResult(result: unknown): void {
    vi.spyOn(dialog, 'open').mockReturnValue({
      afterClosed: () => of(result),
    } as unknown as ReturnType<MatDialog['open']>);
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
    dialog = TestBed.inject(MatDialog);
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

    it('creates a household inline, refreshes the list, and makes it active', async () => {
      const created = { id: 'h2', name: 'Other Home' } as Household;
      mockClient({ households: [household, created], chronicles: [] });
      vi.spyOn(defaultBffClient, 'createHousehold').mockResolvedValue(created);
      mockDialogResult('Other Home');

      await component.createHousehold();

      expect(defaultBffClient.createHousehold).toHaveBeenCalledWith('Other Home');
      expect(defaultBffClient.listHouseholds).toHaveBeenCalled();
      expect(component.session.activeHouseholdId()).toBe('h2');
      expect(defaultBffClient.listChronicles).toHaveBeenCalledWith('h2');
      expect(component.notice()).toContain('Other Home');
    });

    it('creates a chronicle for the selected household and makes it active', async () => {
      const created = {
        ...chronicle,
        id: 'c2',
        name: 'Theo',
        age: 'newborn',
        memoryCount: 0,
      } as ChildChronicle;
      component.session.setHouseholds([household]);
      mockClient({ chronicles: [chronicle, created] });
      vi.spyOn(defaultBffClient, 'createChronicle').mockResolvedValue(created);
      mockDialogResult('Theo');

      await component.createChronicle();

      expect(defaultBffClient.createChronicle).toHaveBeenCalledWith('h1', 'Theo');
      expect(defaultBffClient.listChronicles).toHaveBeenCalledWith('h1');
      expect(component.session.chronicles()).toHaveLength(2);
      expect(component.session.activeChronicleId()).toBe('c2');
      expect(component.notice()).toContain('Theo');
    });

    it('reports an error when creating a chronicle without a household', async () => {
      mockClient();
      const openSpy = vi.spyOn(dialog, 'open');

      await component.createChronicle();

      expect(openSpy).not.toHaveBeenCalled();
      expect(component.error()).toContain('household');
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

    it('offers header create actions and an inline chronicle create action in empty state', async () => {
      mockClient({ chronicles: [] });
      await render();
      const text = fixture.nativeElement.textContent;
      expect(text).toContain('New household');
      expect(text).toContain('New chronicle');
      expect(text).toContain('Create chronicle');
    });

    it('offers an inline household create action in the no-households empty state', async () => {
      mockClient({ households: [], chronicles: [] });
      await render();
      const buttons = Array.from(
        fixture.nativeElement.querySelectorAll('button') as NodeListOf<HTMLButtonElement>,
      );
      expect(buttons.some((button) => button.textContent?.trim() === 'Create household')).toBe(
        true,
      );
    });
  });
});
