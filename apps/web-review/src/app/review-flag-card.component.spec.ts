import { ComponentFixture, TestBed } from '@angular/core/testing';
import { vi } from 'vitest';
import { ReviewFlagCardComponent } from './review-flag-card.component';
import { ReviewFlagDocument } from './review-flag.model';

describe('ReviewFlagCardComponent', () => {
  let fixture: ComponentFixture<ReviewFlagCardComponent>;
  let component: ReviewFlagCardComponent;

  const memoryFlag: ReviewFlagDocument = {
    id: 'f1',
    type: 'memory',
    reason: 'Possible sensitive detail',
    score: 0.8,
    authorAlias: 'Gaga',
    contentPreview: 'A memory preview',
    status: 'pending',
    timestamp: '2026-01-01T00:00:00Z',
  };

  const aliasFlag: ReviewFlagDocument = {
    id: 'f2',
    type: 'alias',
    reason: 'Alias change requested',
    score: 0.4,
    authorAlias: 'Auntie',
    contentPreview: 'Auntie → Aunt',
    requestedAlias: 'Aunt',
    status: 'pending',
    timestamp: '2026-01-01T00:00:00Z',
    contributorId: 'contrib-1',
    chronicleId: 'chron-1',
    householdId: 'hh-1',
  };

  function render(flag: ReviewFlagDocument, busy = false): void {
    fixture = TestBed.createComponent(ReviewFlagCardComponent);
    component = fixture.componentInstance;
    fixture.componentRef.setInput('flag', flag);
    fixture.componentRef.setInput('busy', busy);
    fixture.detectChanges();
  }

  function button(label: string): HTMLButtonElement {
    return Array.from(
      fixture.nativeElement.querySelectorAll('button') as NodeListOf<HTMLButtonElement>,
    ).find((item) => item.textContent?.trim() === label) as HTMLButtonElement;
  }

  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [ReviewFlagCardComponent],
    }).compileComponents();
  });

  describe('rendering', () => {
    it('renders a memory flag with human-language reason, contributor and distinct actions', () => {
      render(memoryFlag);
      const text = fixture.nativeElement.textContent as string;
      expect(text).toContain('Memory Flag');
      expect(text).toContain('Memory from Gaga');
      expect(text).toContain('Possible sensitive detail');
      expect(text).toContain('Pending review');
      expect(text).toContain('Approve & keep');
      expect(text).toContain('Edit reason');
      expect(text).toContain('Dismiss flag');
      expect(text).toContain('Hide memory');
      expect(text).toContain('Dismiss closes the flag without hiding the memory');
      expect(text).not.toContain('Apply alias');
      expect(fixture.nativeElement.querySelector('.mw-status-badge')).not.toBeNull();
    });

    it('keeps technical score details secondary in a collapsed disclosure', () => {
      render(memoryFlag);
      const details = fixture.nativeElement.querySelector(
        'details.technical-details',
      ) as HTMLDetailsElement;
      expect(details.open).toBe(false);
      expect(details.textContent).toContain('80%');
      expect(details.textContent).toContain('score 0.8');
    });

    it('renders an alias request with distinct labels and consequences', () => {
      render(aliasFlag);
      const text = fixture.nativeElement.textContent as string;
      expect(text).toContain('Alias Request');
      expect(text).toContain('Requested change: Auntie → Aunt');
      expect(text).toContain('Apply alias');
      expect(text).toContain('Reject request');
      expect(text).toContain('Rejecting keeps their current alias');
      expect(text).not.toContain('Approve & keep');
    });

    it('omits an empty preview and a zero score', () => {
      render({ ...memoryFlag, contentPreview: '', score: 0 });
      const text = fixture.nativeElement.textContent as string;
      expect(text).not.toContain('score');
      expect(fixture.nativeElement.querySelector('.preview')).toBeNull();
      expect(text).toContain('No memory text was included');
    });

    it('shows readable status labels distinguishing alias outcomes', () => {
      render({ ...aliasFlag, status: 'approved' });
      expect(fixture.nativeElement.querySelector('.mw-status-badge')?.textContent).toContain(
        'Applied',
      );
      render({ ...memoryFlag, status: 'dismissed' });
      expect(fixture.nativeElement.querySelector('.mw-status-badge')?.textContent).toContain(
        'Dismissed',
      );
    });

    it('labels actions with the flag context for assistive technology', () => {
      render(memoryFlag);
      expect(
        fixture.nativeElement.querySelector('[aria-label="Approve memory flag from Gaga"]'),
      ).not.toBeNull();
      expect(
        fixture.nativeElement.querySelector('[aria-label="Hide memory flag from Gaga"]'),
      ).not.toBeNull();
    });

    it('disables Apply when the alias request lacks contributor details', () => {
      render({ ...aliasFlag, contributorId: undefined });
      expect(button('Apply alias').disabled).toBe(true);
    });

    it('shows a working state while busy and disables every action', () => {
      render(memoryFlag, true);
      expect(fixture.nativeElement.querySelector('.mw-status-badge')?.textContent).toContain(
        'Working…',
      );
      expect(fixture.nativeElement.querySelector('mat-card')?.getAttribute('aria-busy')).toBe(
        'true',
      );
      for (const label of ['Approve & keep', 'Edit reason', 'Dismiss flag', 'Hide memory']) {
        expect(button(label).disabled).toBe(true);
      }
    });
  });

  describe('duplicate context', () => {
    it('shows authorized candidate details side by side with the current memory', () => {
      render({
        ...memoryFlag,
        reason: 'Possible duplicate',
        duplicateCandidate: {
          id: 'm2',
          authorAlias: 'Grandpa Pete',
          date: '2026-11-30',
          text: 'Baked cookies together',
        },
      });
      const panel = fixture.nativeElement.querySelector('.duplicate-panel') as HTMLElement;
      expect(panel).not.toBeNull();
      const text = panel.textContent as string;
      expect(text).toContain('This memory');
      expect(text).toContain('A memory preview');
      expect(text).toContain('Possible match');
      expect(text).toContain('Baked cookies together');
      expect(text).toContain('From Grandpa Pete');
      expect(text).toContain('Nov 30, 2026');
    });

    it('shows explicit unavailable context without inventing a match', () => {
      render({ ...memoryFlag, reason: 'Possible duplicate', duplicateCandidate: undefined });
      const panel = fixture.nativeElement.querySelector('.duplicate-panel') as HTMLElement;
      expect(panel).not.toBeNull();
      expect(panel.textContent).toContain('Match details unavailable');
      expect(panel.textContent).toContain("aren't included with this flag");
      expect(panel.textContent).toContain('no match is assumed');
    });

    it('does not show duplicate context for non-duplicate memory flags', () => {
      render(memoryFlag);
      expect(fixture.nativeElement.querySelector('.duplicate-panel')).toBeNull();
    });
  });

  describe('outputs', () => {
    it('emits the memory actions', () => {
      render(memoryFlag);
      const approve = vi.fn();
      const edit = vi.fn();
      const dismiss = vi.fn();
      const hide = vi.fn();
      component.approve.subscribe(approve);
      component.edit.subscribe(edit);
      component.dismiss.subscribe(dismiss);
      component.hide.subscribe(hide);

      button('Approve & keep').click();
      button('Edit reason').click();
      button('Dismiss flag').click();
      button('Hide memory').click();

      expect(approve).toHaveBeenCalledTimes(1);
      expect(edit).toHaveBeenCalledTimes(1);
      expect(dismiss).toHaveBeenCalledTimes(1);
      expect(hide).toHaveBeenCalledTimes(1);
    });

    it('emits the alias actions', () => {
      render(aliasFlag);
      const apply = vi.fn();
      const reject = vi.fn();
      component.apply.subscribe(apply);
      component.reject.subscribe(reject);

      button('Apply alias').click();
      button('Reject request').click();

      expect(apply).toHaveBeenCalledTimes(1);
      expect(reject).toHaveBeenCalledTimes(1);
    });
  });
});
