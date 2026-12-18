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
    it('renders a memory flag with its memory actions', () => {
      render(memoryFlag);
      const text = fixture.nativeElement.textContent as string;
      expect(text).toContain('Memory Flag');
      expect(text).toContain('Possible sensitive detail');
      expect(text).toContain('score 0.8');
      expect(text).toContain('Approve');
      expect(text).toContain('Edit');
      expect(text).toContain('Dismiss');
      expect(text).toContain('Hide');
      expect(text).not.toContain('Apply');
    });

    it('renders an alias request with its alias actions', () => {
      render(aliasFlag);
      const text = fixture.nativeElement.textContent as string;
      expect(text).toContain('Alias Request');
      expect(text).toContain('Requested alias:');
      expect(text).toContain('Apply');
      expect(text).toContain('Reject');
      expect(text).not.toContain('Approve');
    });

    it('omits an empty preview and a zero score', () => {
      render({ ...memoryFlag, contentPreview: '', score: 0 });
      const text = fixture.nativeElement.textContent as string;
      expect(text).not.toContain('score');
      expect(fixture.nativeElement.querySelector('.preview')).toBeNull();
    });

    it('shows the status label, distinguishing alias outcomes', () => {
      render({ ...aliasFlag, status: 'approved' });
      expect(fixture.nativeElement.querySelector('mat-chip')?.textContent).toContain('Applied');
      render({ ...memoryFlag, status: 'dismissed' });
      expect(fixture.nativeElement.querySelector('mat-chip')?.textContent).toContain('Dismissed');
    });

    it('labels actions with the flag context', () => {
      render(memoryFlag);
      expect(
        fixture.nativeElement.querySelector('[aria-label="Approve memory flag from Gaga"]'),
      ).not.toBeNull();
    });

    it('disables Apply when the alias request lacks contributor details', () => {
      render({ ...aliasFlag, contributorId: undefined });
      expect(button('Apply').disabled).toBe(true);
    });

    it('disables every action while busy', () => {
      render(memoryFlag, true);
      for (const label of ['Approve', 'Edit', 'Dismiss', 'Hide']) {
        expect(button(label).disabled).toBe(true);
      }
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

      button('Approve').click();
      button('Edit').click();
      button('Dismiss').click();
      button('Hide').click();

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

      button('Apply').click();
      button('Reject').click();

      expect(apply).toHaveBeenCalledTimes(1);
      expect(reject).toHaveBeenCalledTimes(1);
    });
  });
});
