import { ComponentFixture, TestBed } from '@angular/core/testing';
import type { Memory } from '@memorywell/ts-lib-domain';
import { RecentActivityFeedComponent } from './recent-activity-feed.component';

describe('RecentActivityFeedComponent', () => {
  let fixture: ComponentFixture<RecentActivityFeedComponent>;
  let component: RecentActivityFeedComponent;

  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [RecentActivityFeedComponent],
    }).compileComponents();
    fixture = TestBed.createComponent(RecentActivityFeedComponent);
    component = fixture.componentInstance;
  });

  it('creates the component', () => {
    expect(component).toBeTruthy();
  });

  it('renders empty state when no memories', () => {
    fixture.componentRef.setInput('memories', []);
    fixture.componentRef.setInput('loading', false);
    fixture.detectChanges();
    expect(fixture.nativeElement.textContent).toContain('No memories yet');
  });

  it('renders show more button when hasMore', () => {
    const memories = [
      {
        id: '1',
        chronicleId: 'c1',
        authorName: 'A',
        authorAlias: 'A',
        authorRelation: 'x',
        date: '2026-01-01',
        text: 'm',
      },
    ] as Memory[];
    fixture.componentRef.setInput('memories', memories);
    fixture.componentRef.setInput('hasMore', true);
    fixture.detectChanges();
    expect(fixture.nativeElement.textContent).toContain('Show more');
  });
});
