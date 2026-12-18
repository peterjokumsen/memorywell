import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { DashboardComponent } from './dashboard.component';

describe('DashboardComponent', () => {
  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [DashboardComponent],
      providers: [provideRouter([])],
    }).compileComponents();
  });

  it('creates the dashboard component', () => {
    const fixture = TestBed.createComponent(DashboardComponent);
    expect(fixture.componentInstance).toBeTruthy();
  });

  it('slices recent memories according to visibleCount', () => {
    const fixture = TestBed.createComponent(DashboardComponent);
    const comp = fixture.componentInstance;
    comp.allMemories.set([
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
    ]);
    comp.visibleCount.set(1);
    expect(comp.recentMemories().length).toBe(1);
    expect(comp.recentMemories()[0].id).toBe('1');
    expect(comp.hasMore()).toBe(true);
  });

  it('showMore increases visibleCount', () => {
    const fixture = TestBed.createComponent(DashboardComponent);
    const comp = fixture.componentInstance;
    comp.visibleCount.set(5);
    comp.showMore();
    expect(comp.visibleCount()).toBe(10);
  });
});
