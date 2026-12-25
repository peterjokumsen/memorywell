import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import type { ChildChronicle, Memory } from '@memorywell/ts-lib-domain';
import { RecentActivityFeedComponent } from './recent-activity-feed.component';

describe('RecentActivityFeedComponent', () => {
  let fixture: ComponentFixture<RecentActivityFeedComponent>;
  let component: RecentActivityFeedComponent;

  const memory = {
    id: 'm1',
    chronicleId: 'c1',
    authorName: 'A',
    authorAlias: 'Nana',
    authorRelation: 'x',
    date: '2026-01-01',
    text: 'First steps',
    milestoneChapter: 'Toddler years',
  } as Memory;

  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [RecentActivityFeedComponent],
      providers: [provideRouter([])],
    }).compileComponents();
    fixture = TestBed.createComponent(RecentActivityFeedComponent);
    component = fixture.componentInstance;
  });

  describe('component', () => {
    it('creates the component', () => {
      expect(component).toBeTruthy();
    });
  });

  describe('template', () => {
    it('shows a loading message while loading', () => {
      fixture.componentRef.setInput('loading', true);
      fixture.detectChanges();
      expect(fixture.nativeElement.textContent).toContain('Loading activity');
    });

    it('renders the empty state when there are no memories', () => {
      fixture.componentRef.setInput('memories', []);
      fixture.componentRef.setInput('loading', false);
      fixture.detectChanges();
      expect(fixture.nativeElement.textContent).toContain('No memories yet');
    });

    it('renders memory text before contributor metadata and a readable date', () => {
      fixture.componentRef.setInput('memories', [memory]);
      fixture.detectChanges();
      const card = fixture.nativeElement.querySelector('mw-memory-card') as HTMLElement;
      const text = card.querySelector('.mw-memory-card__text') as HTMLElement;
      const author = card.querySelector('.mw-memory-card__author') as HTMLElement;
      expect(text.textContent).toContain('First steps');
      expect(author.textContent).toContain('Nana');
      expect(card.textContent).toContain('Jan 1, 2026');
      expect(card.textContent).not.toContain('2026-01-01');
      expect(Boolean(text.compareDocumentPosition(author) & Node.DOCUMENT_POSITION_FOLLOWING)).toBe(
        true,
      );
      expect(card.textContent).toContain('Toddler years');
    });

    it('shows Prompter and capture actions only when permitted', () => {
      fixture.componentRef.setInput('memories', []);
      fixture.detectChanges();
      expect(fixture.nativeElement.textContent).not.toContain('Ask Prompter');
      expect(fixture.nativeElement.querySelector('.mw-empty-actions a')).toBeNull();

      fixture.componentRef.setInput('canPrompt', true);
      fixture.componentRef.setInput('canContribute', true);
      fixture.detectChanges();
      expect(fixture.nativeElement.textContent).toContain('Ask Prompter');
      expect(fixture.nativeElement.querySelector('.mw-empty-actions a')).not.toBeNull();
    });

    it('hides the show more button when there is nothing more', () => {
      fixture.componentRef.setInput('memories', [memory]);
      fixture.componentRef.setInput('hasMore', false);
      fixture.detectChanges();
      expect(fixture.nativeElement.textContent).not.toContain('Show more');
    });

    it('emits showMore when the Show more button is clicked', () => {
      fixture.componentRef.setInput('memories', [memory]);
      fixture.componentRef.setInput('hasMore', true);
      fixture.detectChanges();
      let emitted = 0;
      component.showMore.subscribe(() => emitted++);
      const button: HTMLButtonElement = fixture.nativeElement.querySelector('.show-more');
      button.click();
      expect(emitted).toBe(1);
    });
  });

  it('identifies the relevant chronicle when authorized chronicle data exists', () => {
    const chronicles = [
      { id: 'c1', name: 'Mila' } as ChildChronicle,
      { id: 'c2', name: 'Theo' } as ChildChronicle,
    ];
    fixture.componentRef.setInput('chronicles', chronicles);
    fixture.componentRef.setInput('memories', [
      memory,
      { ...memory, id: 'm2', chronicleId: 'c2', text: 'Second memory' },
      { ...memory, id: 'm3', chronicleId: 'unknown', text: 'Unknown chronicle' },
    ]);
    fixture.detectChanges();
    const cards = fixture.nativeElement.querySelectorAll('mw-memory-card');
    expect(cards[0].textContent).toContain('For Mila');
    expect(cards[1].textContent).toContain('For Theo');
    expect(cards[2].textContent).not.toContain('For ');
  });

  it('explains household activity counts and uses a contextual privacy menu for owners', () => {
    fixture.componentRef.setInput('memories', [memory]);
    fixture.componentRef.setInput('canManagePrivacy', true);
    fixture.detectChanges();
    expect(fixture.nativeElement.querySelector('.mw-memory-card__privacy-menu')).not.toBeNull();
    expect(fixture.nativeElement.querySelector('.mw-memory-card__privacy')).toBeNull();

    fixture.componentRef.setInput('memories', []);
    fixture.detectChanges();
    expect(fixture.nativeElement.textContent).toContain('full archive');
    expect(fixture.nativeElement.textContent).toContain('privacy-restricted');
  });

  it('shows a distinct error state with retry instead of the empty state', () => {
    fixture.componentRef.setInput('error', 'We could not load recent activity.');
    fixture.componentRef.setInput('memories', []);
    fixture.componentRef.setInput('loading', false);
    fixture.detectChanges();
    const text = fixture.nativeElement.textContent as string;
    expect(text).toContain('Recent activity unavailable');
    expect(text).not.toContain('No memories yet');
    expect(fixture.nativeElement.querySelector('mw-error-state [role="alert"]')).not.toBeNull();
    let retried = 0;
    component.retry.subscribe(() => retried++);
    (fixture.nativeElement.querySelector('mw-error-state button') as HTMLButtonElement).click();
    expect(retried).toBe(1);
  });
});
