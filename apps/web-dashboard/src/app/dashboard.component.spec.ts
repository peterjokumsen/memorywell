import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { defaultBffClient } from '@memorywell/ts-lib-api-client';
import type { ChildChronicle, Household, Memory } from '@memorywell/ts-lib-domain';
import { vi } from 'vitest';
import { DashboardComponent } from './dashboard.component';

describe('DashboardComponent', () => {
  let fixture: ComponentFixture<DashboardComponent>;
  let component: DashboardComponent;

  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [DashboardComponent],
      providers: [provideRouter([])],
    }).compileComponents();
    fixture = TestBed.createComponent(DashboardComponent);
    component = fixture.componentInstance;
  });

  it('creates the dashboard component', () => {
    expect(component).toBeTruthy();
  });

  it('slices and sorts recent memories according to visibleCount', () => {
    component.allMemories.set([
      {
        id: '1',
        chronicleId: 'c1',
        authorName: 'A',
        authorAlias: 'A',
        authorRelation: 'x',
        date: '2026-01-02',
        text: 'm2',
      },
      {
        id: '2',
        chronicleId: 'c1',
        authorName: 'B',
        authorAlias: 'B',
        authorRelation: 'y',
        date: '2026-01-01',
        text: 'm1',
      },
    ] as Memory[]);
    component.visibleCount.set(1);
    expect(component.recentMemories().length).toBe(1);
    expect(component.recentMemories()[0].id).toBe('1');
    expect(component.hasMore()).toBe(true);
  });

  it('showMore increases visibleCount by page size', () => {
    component.visibleCount.set(5);
    component.showMore();
    expect(component.visibleCount()).toBe(10);
  });

  it('hasMore is false when all memories visible', () => {
    component.allMemories.set([
      {
        id: '1',
        chronicleId: 'c1',
        authorName: 'A',
        authorAlias: 'A',
        authorRelation: 'x',
        date: '2026-01-02',
        text: 'm',
      },
    ] as Memory[]);
    component.visibleCount.set(5);
    expect(component.hasMore()).toBe(false);
  });

  it('loads households on init', async () => {
    const households = [{ id: 'h1', name: 'Home' }] as Household[];
    vi.spyOn(defaultBffClient, 'listHouseholds').mockResolvedValue(households);
    vi.spyOn(defaultBffClient, 'listChronicles').mockResolvedValue([]);
    vi.spyOn(defaultBffClient, 'listFlags').mockResolvedValue([]);
    vi.spyOn(defaultBffClient, 'listMemories').mockResolvedValue([]);
    await component.ngOnInit();
    expect(defaultBffClient.listHouseholds).toHaveBeenCalled();
    expect(component.loading()).toBe(false);
  });

  it('loads chronicles and pending reviews for a household', async () => {
    const chronicles = [
      { id: 'c1', name: 'Child', age: '5', avatar: '', memoryCount: 1, lastActivity: 'today' },
    ] as ChildChronicle[];
    vi.spyOn(defaultBffClient, 'listChronicles').mockResolvedValue(chronicles);
    vi.spyOn(defaultBffClient, 'listFlags').mockResolvedValue([
      {
        id: 'f1',
        type: 'memory',
        reason: 'r',
        score: 1,
        authorAlias: 'a',
        contentPreview: 'p',
        status: 'pending',
        timestamp: 't',
      },
      {
        id: 'f2',
        type: 'memory',
        reason: 'r',
        score: 1,
        authorAlias: 'a',
        contentPreview: 'p',
        status: 'approved',
        timestamp: 't',
      },
    ] as any);
    vi.spyOn(defaultBffClient, 'listMemories').mockResolvedValue([]);
    await component.loadHousehold('h1');
    expect(component.pendingReviews()).toBe(1);
    expect(component.session.chronicles().length).toBe(1);
  });

  it('onHouseholdChange selects household and reloads', async () => {
    vi.spyOn(defaultBffClient, 'listChronicles').mockResolvedValue([]);
    vi.spyOn(defaultBffClient, 'listFlags').mockResolvedValue([]);
    vi.spyOn(defaultBffClient, 'listMemories').mockResolvedValue([]);
    await component.onHouseholdChange('h2');
    expect(component.session.activeHouseholdId()).toBe('h2');
  });
});
