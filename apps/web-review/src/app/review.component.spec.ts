import { ComponentFixture, TestBed } from '@angular/core/testing';
import { MatDialog } from '@angular/material/dialog';
import { By } from '@angular/platform-browser';
import {
  ApiError,
  defaultBffClient,
  friendlyMessageForStatus,
  UserFacingError,
} from '@memorywell/ts-lib-api-client';
import type { ReviewFlag } from '@memorywell/ts-lib-domain';
import { ReviewFlagsService, SessionContextService } from '@memorywell/web-lib-auth';
import { of } from 'rxjs';
import { vi } from 'vitest';
import { ReviewFlagCardComponent } from './review-flag-card.component';
import { ReviewQueueService } from './review-queue.service';
import { ReviewComponent } from './review.component';

type FlagDoc = ReviewFlag & {
  contributorId?: string;
  chronicleId?: string;
  householdId?: string;
};

describe('ReviewComponent', () => {
  let fixture: ComponentFixture<ReviewComponent>;
  let component: ReviewComponent;
  let dialog: MatDialog;
  let queue: ReviewQueueService;
  let session: SessionContextService;
  let reviewFlags: ReviewFlagsService;

  const memoryFlag: FlagDoc = {
    id: 'f1',
    type: 'memory',
    reason: 'Possible sensitive detail',
    score: 0.8,
    authorAlias: 'Gaga',
    contentPreview: 'A memory preview',
    status: 'pending',
    timestamp: '2026-01-01T00:00:00Z',
  };

  const aliasFlag: FlagDoc = {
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

  function mockLoad(flags: FlagDoc[] = []): void {
    vi.spyOn(defaultBffClient, 'listFlags').mockResolvedValue(flags);
  }

  function mockDialogResult(result: unknown): void {
    vi.spyOn(dialog, 'open').mockReturnValue({
      afterClosed: () => of(result),
    } as unknown as ReturnType<MatDialog['open']>);
  }

  function mockFlagUpdate(): ReturnType<typeof vi.spyOn> {
    return vi
      .spyOn(defaultBffClient, 'updateFlagStatus')
      .mockResolvedValue({ ...memoryFlag, status: 'approved' });
  }

  async function render(): Promise<void> {
    fixture.detectChanges();
    await new Promise((resolve) => setTimeout(resolve));
    fixture.detectChanges();
  }

  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [ReviewComponent],
    }).compileComponents();
    fixture = TestBed.createComponent(ReviewComponent);
    component = fixture.componentInstance;
    dialog = TestBed.inject(MatDialog);
    queue = TestBed.inject(ReviewQueueService);
    session = TestBed.inject(SessionContextService);
    reviewFlags = TestBed.inject(ReviewFlagsService);
    session.selectHousehold('hh-1');
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  describe('queue loading', () => {
    it('loads pending flags for the active household', async () => {
      const approved = { ...memoryFlag, id: 'f3', status: 'approved' } as ReviewFlag;
      mockLoad([memoryFlag, approved]);
      await component.ngOnInit();
      expect(defaultBffClient.listFlags).toHaveBeenCalledWith('hh-1');
      expect(component.flags()).toHaveLength(1);
      expect(component.flags()[0].id).toBe('f1');
      expect(component.loading()).toBe(false);
    });

    it('queries without a household filter when none is active', async () => {
      session.selectHousehold(null);
      mockLoad();
      await component.ngOnInit();
      expect(defaultBffClient.listFlags).toHaveBeenCalledWith(undefined);
    });

    it('normalizes documents with missing optional fields', async () => {
      mockLoad([{ id: 'f9', status: 'pending', requestedAlias: 'Aunt' } as FlagDoc]);
      await component.ngOnInit();
      const flag = component.flags()[0];
      expect(flag.type).toBe('alias');
      expect(flag.reason).toBe('No reason provided');
      expect(flag.authorAlias).toBe('Unknown contributor');
    });

    it('invalidates shared review count cache after mutation actions', async () => {
      component.flags.set([memoryFlag]);
      const invalidate = vi.spyOn(reviewFlags, 'invalidate');
      vi.spyOn(defaultBffClient, 'updateFlagStatus').mockResolvedValue({
        ...memoryFlag,
        status: 'approved',
      });
      await component.resolveMemory(component.flags()[0], 'approved');
      expect(invalidate).toHaveBeenCalledWith('hh-1');

      component.flags.set([aliasFlag]);
      vi.spyOn(queue, 'applyAlias').mockResolvedValue({
        ...aliasFlag,
        status: 'approved',
      } as ReviewFlag);
      await component.applyAlias(component.flags()[0]);
      expect(invalidate).toHaveBeenCalledTimes(2);
    });

    it('sets a friendly fallback when loading fails with an unknown error', async () => {
      vi.spyOn(defaultBffClient, 'listFlags').mockRejectedValue(new Error('boom'));
      await component.ngOnInit();
      expect(component.loadError()).toBe('We could not load the review queue. Please try again.');
      expect(component.loadError()).not.toContain('boom');
      expect(component.loading()).toBe(false);
    });

    it('reloads the queue when the active household changes', async () => {
      const listFlags = vi
        .spyOn(defaultBffClient, 'listFlags')
        .mockImplementation(async (householdId) =>
          householdId === 'hh-2' ? [aliasFlag] : [memoryFlag],
        );
      await render();
      expect(listFlags).toHaveBeenCalledTimes(1);
      expect(component.flags().map((flag) => flag.id)).toEqual(['f1']);

      session.selectHousehold('hh-2');
      fixture.detectChanges();
      await new Promise((resolve) => setTimeout(resolve));
      fixture.detectChanges();

      expect(listFlags).toHaveBeenCalledTimes(2);
      expect(listFlags).toHaveBeenLastCalledWith('hh-2');
      expect(component.flags().map((flag) => flag.id)).toEqual(['f2']);
    });

    it('does not reload when the household remains unchanged', async () => {
      const listFlags = vi.spyOn(defaultBffClient, 'listFlags').mockResolvedValue([memoryFlag]);
      await render();
      expect(listFlags).toHaveBeenCalledTimes(1);

      session.selectHousehold('hh-1');
      fixture.detectChanges();
      await new Promise((resolve) => setTimeout(resolve));

      expect(listFlags).toHaveBeenCalledTimes(1);
    });

    it('shows a friendly message without technical details for API failures', async () => {
      vi.spyOn(defaultBffClient, 'listFlags').mockRejectedValue(
        new ApiError(
          503,
          friendlyMessageForStatus(503),
          { error: 'down' },
          {
            path: '/api/flags',
            technicalMessage: 'BFF request failed (503): /api/flags',
          },
        ),
      );
      await component.ngOnInit();
      expect(component.loadError()).toBe(
        'Something went wrong on our end. Please try again in a moment.',
      );
      expect(component.loadError()).not.toMatch(/BFF request failed|503|\/api\/flags/);
    });
  });

  describe('memory flag actions', () => {
    it('approves without confirmation, removes the card and announces it', async () => {
      component.flags.set([memoryFlag]);
      const update = mockFlagUpdate();
      await component.resolveMemory(component.flags()[0], 'approved');
      expect(update).toHaveBeenCalledWith('f1', 'approved');
      expect(component.flags()).toHaveLength(0);
      expect(component.announcement()).toContain('approved');
    });

    it('asks for confirmation before hiding and does nothing when cancelled', async () => {
      component.flags.set([memoryFlag]);
      const update = mockFlagUpdate();
      mockDialogResult(false);
      await component.resolveMemory(component.flags()[0], 'hidden');
      expect(dialog.open).toHaveBeenCalled();
      expect(update).not.toHaveBeenCalled();
      expect(component.flags()).toHaveLength(1);
    });

    it('hides after confirmation', async () => {
      component.flags.set([memoryFlag]);
      const update = mockFlagUpdate();
      mockDialogResult(true);
      await component.resolveMemory(component.flags()[0], 'hidden');
      expect(update).toHaveBeenCalledWith('f1', 'hidden');
      expect(component.flags()).toHaveLength(0);
    });

    it('rolls the status back and shows an error when the update fails', async () => {
      component.flags.set([memoryFlag]);
      vi.spyOn(defaultBffClient, 'updateFlagStatus').mockRejectedValue(new Error('write failed'));
      await component.resolveMemory(component.flags()[0], 'approved');
      expect(component.flags()).toHaveLength(1);
      expect(component.flags()[0].status).toBe('pending');
      expect(component.error()).toBe('We could not update this flag. Please try again.');
      expect(component.error()).not.toContain('write failed');
    });

    it('patches the reason through the edit dialog', async () => {
      component.flags.set([memoryFlag]);
      mockDialogResult('  Clearer reason  ');
      const patch = vi.spyOn(defaultBffClient, 'patch').mockResolvedValue({});
      await component.editReason(component.flags()[0]);
      expect(patch).toHaveBeenCalledWith('flags', 'f1', { reason: 'Clearer reason' });
      expect(component.flags()[0].reason).toBe('Clearer reason');
    });

    it('does not patch when the edit dialog is cancelled', async () => {
      component.flags.set([memoryFlag]);
      mockDialogResult(null);
      const patch = vi.spyOn(defaultBffClient, 'patch').mockResolvedValue({});
      await component.editReason(component.flags()[0]);
      expect(patch).not.toHaveBeenCalled();
    });

    it('shows an error when the reason patch fails', async () => {
      component.flags.set([memoryFlag]);
      mockDialogResult('New reason');
      vi.spyOn(defaultBffClient, 'patch').mockRejectedValue(new Error('patch failed'));
      await component.editReason(component.flags()[0]);
      expect(component.error()).toBe('We could not update the flag reason. Please try again.');
      expect(component.flags()[0].reason).toBe('Possible sensitive detail');
    });
  });

  describe('pessimistic queue semantics', () => {
    it('keeps the card and pending status visible with a busy state until approval succeeds', async () => {
      component.flags.set([memoryFlag]);
      let resolveUpdate: (value: ReviewFlag) => void = () => undefined;
      const pending = new Promise<ReviewFlag>((resolve) => {
        resolveUpdate = resolve;
      });
      vi.spyOn(defaultBffClient, 'updateFlagStatus').mockReturnValue(pending);
      const action = component.resolveMemory(component.flags()[0], 'approved');
      await Promise.resolve();
      expect(component.flags()).toHaveLength(1);
      expect(component.flags()[0].status).toBe('pending');
      expect(component.isBusy(component.flags()[0])).toBe(true);

      resolveUpdate({ ...memoryFlag, status: 'approved' });
      await action;
      expect(component.flags()).toHaveLength(0);
      expect(component.isBusy(memoryFlag)).toBe(false);
    });

    it('restores the exact prior queue on a failed approval', async () => {
      const second = { ...memoryFlag, id: 'f2' };
      const prior = [memoryFlag, second];
      component.flags.set(prior);
      vi.spyOn(defaultBffClient, 'updateFlagStatus').mockRejectedValue(new Error('write failed'));
      await component.resolveMemory(component.flags()[0], 'approved');
      expect(component.flags()).toEqual(prior);
      expect(component.flags()[0].status).toBe('pending');
      expect(component.error()).toBe('We could not update this flag. Please try again.');
      expect(component.isBusy(memoryFlag)).toBe(false);
    });

    it('keeps an alias card pending and busy until rejection succeeds', async () => {
      component.flags.set([aliasFlag]);
      mockDialogResult(true);
      let resolveUpdate: (value: ReviewFlag) => void = () => undefined;
      const pending = new Promise<ReviewFlag>((resolve) => {
        resolveUpdate = resolve;
      });
      vi.spyOn(defaultBffClient, 'updateFlagStatus').mockReturnValue(pending);
      const action = component.rejectAlias(component.flags()[0]);
      await new Promise((resolve) => setTimeout(resolve));
      expect(component.flags()).toHaveLength(1);
      expect(component.flags()[0].status).toBe('pending');
      expect(component.isBusy(component.flags()[0])).toBe(true);

      resolveUpdate({ ...aliasFlag, status: 'dismissed' });
      await action;
      expect(component.flags()).toHaveLength(0);
    });

    it('uses distinct destructive and default confirmations for hide and dismiss', async () => {
      component.flags.set([memoryFlag]);
      mockDialogResult(false);
      await component.resolveMemory(component.flags()[0], 'hidden');
      expect(dialog.open).toHaveBeenLastCalledWith(
        expect.anything(),
        expect.objectContaining({
          data: expect.objectContaining({
            tone: 'danger',
            confirmLabel: 'Hide memory',
            title: 'Hide this memory from family views?',
          }),
        }),
      );

      await component.resolveMemory(component.flags()[0], 'dismissed');
      expect(dialog.open).toHaveBeenLastCalledWith(
        expect.anything(),
        expect.objectContaining({
          data: expect.objectContaining({
            tone: 'default',
            confirmLabel: 'Dismiss flag',
            title: 'Dismiss this flag?',
          }),
        }),
      );
    });
  });

  describe('alias actions', () => {
    it('delegates an apply to the queue service, removes the card and announces it', async () => {
      component.flags.set([aliasFlag]);
      const apply = vi
        .spyOn(queue, 'applyAlias')
        .mockResolvedValue({ ...aliasFlag, status: 'approved' } as ReviewFlag);
      await component.applyAlias(component.flags()[0]);
      expect(apply).toHaveBeenCalledWith(expect.objectContaining({ id: 'f2' }));
      expect(component.flags()).toHaveLength(0);
      expect(component.announcement()).toContain('Alias applied');
    });

    it('keeps the card and shows the service error when an apply fails', async () => {
      component.flags.set([aliasFlag]);
      vi.spyOn(queue, 'applyAlias').mockRejectedValue(
        new UserFacingError('We could not apply this alias change. Please try again.'),
      );
      await component.applyAlias(component.flags()[0]);
      expect(component.flags()).toHaveLength(1);
      expect(component.error()).toBe('We could not apply this alias change. Please try again.');
    });

    it('uses a friendly fallback when apply fails with an unknown error', async () => {
      component.flags.set([aliasFlag]);
      vi.spyOn(queue, 'applyAlias').mockRejectedValue(new Error('write failed'));
      await component.applyAlias(component.flags()[0]);
      expect(component.error()).toBe('We could not apply this alias change. Please try again.');
      expect(component.error()).not.toContain('write failed');
    });

    it('rejects after confirmation and removes the card', async () => {
      component.flags.set([aliasFlag]);
      const update = mockFlagUpdate();
      mockDialogResult(true);
      await component.rejectAlias(component.flags()[0]);
      expect(update).toHaveBeenCalledWith('f2', 'dismissed');
      expect(component.flags()).toHaveLength(0);
    });

    it('does not reject when the confirmation is cancelled', async () => {
      component.flags.set([aliasFlag]);
      const update = mockFlagUpdate();
      mockDialogResult(false);
      await component.rejectAlias(component.flags()[0]);
      expect(update).not.toHaveBeenCalled();
    });

    it('rolls the status back and shows an error when rejecting fails', async () => {
      component.flags.set([aliasFlag]);
      mockDialogResult(true);
      vi.spyOn(defaultBffClient, 'updateFlagStatus').mockRejectedValue(new Error('nope'));
      await component.rejectAlias(component.flags()[0]);
      expect(component.flags()[0].status).toBe('pending');
      expect(component.error()).toBe('We could not reject this alias request. Please try again.');
    });
  });

  describe('busy state', () => {
    it('tracks busy flags', () => {
      expect(component.isBusy(memoryFlag)).toBe(false);
      component.busyIds.set(new Set([memoryFlag.id]));
      expect(component.isBusy(memoryFlag)).toBe(true);
    });
  });

  describe('template', () => {
    it('renders the empty state when the queue is empty', async () => {
      mockLoad();
      await render();
      expect(fixture.nativeElement.textContent).toContain('All clear');
    });

    it('renders one flag card per pending flag', async () => {
      mockLoad([memoryFlag, aliasFlag]);
      await render();
      expect(fixture.nativeElement.querySelectorAll('mw-review-flag-card')).toHaveLength(2);
    });

    it('renders a friendly error banner without technical details when an action fails', async () => {
      mockLoad([memoryFlag]);
      await render();
      vi.spyOn(defaultBffClient, 'updateFlagStatus').mockRejectedValue(
        new ApiError(
          503,
          friendlyMessageForStatus(503),
          { error: 'down' },
          {
            path: '/api/flags/f1',
            technicalMessage: 'BFF request failed (503): /api/flags/f1',
          },
        ),
      );
      await component.resolveMemory(component.flags()[0], 'approved');
      fixture.detectChanges();
      const text = fixture.nativeElement.textContent;
      expect(text).toContain('Something went wrong on our end. Please try again in a moment.');
      expect(text).not.toMatch(/BFF request failed|503|\/api\/flags/);
    });

    it('renders a friendly fallback without raw error text when an action fails', async () => {
      mockLoad([memoryFlag]);
      await render();
      vi.spyOn(defaultBffClient, 'updateFlagStatus').mockRejectedValue(new Error('write failed'));
      await component.resolveMemory(component.flags()[0], 'approved');
      fixture.detectChanges();
      const text = fixture.nativeElement.textContent;
      expect(text).toContain('We could not update this flag. Please try again.');
      expect(text).not.toContain('write failed');
    });

    it('wires card outputs to the container actions', async () => {
      mockLoad([memoryFlag]);
      await render();
      const update = mockFlagUpdate();
      const approve = fixture.nativeElement.querySelector(
        '[aria-label="Approve memory flag from Gaga"]',
      ) as HTMLButtonElement;
      approve.click();
      await new Promise((resolve) => setTimeout(resolve));
      expect(update).toHaveBeenCalledWith('f1', 'approved');
    });
  });

  describe('state rendering', () => {
    it('renders a distinct load error state and retries loading', async () => {
      const listFlags = vi
        .spyOn(defaultBffClient, 'listFlags')
        .mockRejectedValueOnce(new Error('boom'))
        .mockResolvedValue([]);
      fixture.detectChanges();
      await fixture.whenStable();
      fixture.detectChanges();
      const element = fixture.nativeElement as HTMLElement;
      expect(element.querySelector('mw-error-state')?.textContent).toContain(
        'Review queue unavailable',
      );
      const retry = element.querySelector('mw-error-state button') as HTMLButtonElement;
      retry.click();
      await fixture.whenStable();
      fixture.detectChanges();
      expect(element.textContent).toContain('All clear');
      const refresh = Array.from(element.querySelectorAll('button')).find(
        (button) => button.textContent?.trim() === 'Refresh queue',
      ) as HTMLButtonElement;
      const callsBeforeRefresh = listFlags.mock.calls.length;
      refresh.click();
      await fixture.whenStable();
      expect(listFlags.mock.calls.length).toBeGreaterThan(callsBeforeRefresh);
    });
  });

  describe('focus management', () => {
    afterEach(() => {
      fixture.nativeElement.remove();
    });

    it('moves focus to the next card primary action after removing an item', async () => {
      const second = { ...memoryFlag, id: 'f2', authorAlias: 'Grandpa' };
      mockLoad([memoryFlag, second]);
      await render();
      document.body.appendChild(fixture.nativeElement);
      const cards = fixture.debugElement.queryAll(By.directive(ReviewFlagCardComponent));
      expect(cards).toHaveLength(2);
      vi.spyOn(defaultBffClient, 'updateFlagStatus').mockResolvedValue({
        ...memoryFlag,
        status: 'approved',
      });

      await component.resolveMemory(component.flags()[0], 'approved');
      fixture.detectChanges();
      await fixture.whenStable();

      const active = document.activeElement as HTMLElement | null;
      expect(active?.getAttribute('aria-label')).toBe('Approve memory flag from Grandpa');
    });

    it('moves focus to the queue anchor when the last item is removed', async () => {
      mockLoad([memoryFlag]);
      await render();
      document.body.appendChild(fixture.nativeElement);
      vi.spyOn(defaultBffClient, 'updateFlagStatus').mockResolvedValue({
        ...memoryFlag,
        status: 'approved',
      });

      await component.resolveMemory(component.flags()[0], 'approved');
      fixture.detectChanges();
      await fixture.whenStable();
      fixture.detectChanges();

      const anchor = fixture.nativeElement.querySelector('.review-focus-anchor');
      expect(anchor).not.toBeNull();
      expect(document.activeElement).toBe(anchor);
    });
  });
});
