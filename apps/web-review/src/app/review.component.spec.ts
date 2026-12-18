import { ComponentFixture, TestBed } from '@angular/core/testing';
import { MatDialog } from '@angular/material/dialog';
import { defaultBffClient } from '@memorywell/ts-lib-api-client';
import type { ReviewFlag } from '@memorywell/ts-lib-domain';
import { SessionContextService } from '@memorywell/web-lib-auth';
import { of } from 'rxjs';
import { vi } from 'vitest';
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

    it('sets an error when loading fails', async () => {
      vi.spyOn(defaultBffClient, 'listFlags').mockRejectedValue(new Error('boom'));
      await component.ngOnInit();
      expect(component.error()).toContain('Failed to load review queue');
      expect(component.error()).toContain('boom');
      expect(component.loading()).toBe(false);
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
      expect(component.error()).toContain('Failed to update flag');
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
      expect(component.error()).toContain('Failed to update flag reason');
      expect(component.flags()[0].reason).toBe('Possible sensitive detail');
    });
  });

  describe('alias actions', () => {
    it('delegates an apply to the queue service, removes the card and announces it', async () => {
      component.flags.set([aliasFlag]);
      const apply = vi.spyOn(queue, 'applyAlias').mockResolvedValue();
      await component.applyAlias(component.flags()[0]);
      expect(apply).toHaveBeenCalledWith(expect.objectContaining({ id: 'f2' }), {
        householdId: 'hh-1',
        chronicleId: 'chron-1',
      });
      expect(component.flags()).toHaveLength(0);
      expect(component.announcement()).toContain('Alias applied');
    });

    it('keeps the card and shows the service error when an apply fails', async () => {
      component.flags.set([aliasFlag]);
      vi.spyOn(queue, 'applyAlias').mockRejectedValue(
        new Error('Failed to apply alias: write failed. No changes were kept.'),
      );
      await component.applyAlias(component.flags()[0]);
      expect(component.flags()).toHaveLength(1);
      expect(component.error()).toContain('No changes were kept');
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
      expect(component.error()).toContain('Failed to reject alias request');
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

    it('renders the error banner when an action fails', async () => {
      mockLoad([memoryFlag]);
      await render();
      vi.spyOn(defaultBffClient, 'updateFlagStatus').mockRejectedValue(new Error('write failed'));
      await component.resolveMemory(component.flags()[0], 'approved');
      fixture.detectChanges();
      expect(fixture.nativeElement.textContent).toContain('write failed');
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
});
