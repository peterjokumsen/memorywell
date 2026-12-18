import { ComponentFixture, TestBed } from '@angular/core/testing';
import { MatDialog } from '@angular/material/dialog';
import { defaultBffClient } from '@memorywell/ts-lib-api-client';
import type { Contributor, ReviewFlag } from '@memorywell/ts-lib-domain';
import { SessionContextService } from '@memorywell/web-lib-auth';
import { of } from 'rxjs';
import { vi } from 'vitest';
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
    session = TestBed.inject(SessionContextService);
    session.selectHousehold('hh-1');
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  describe('component', () => {
    it('creates the review component', () => {
      expect(component).toBeTruthy();
    });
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
      mockLoad([
        {
          id: 'f9',
          status: 'pending',
          requestedAlias: 'Aunt',
        } as unknown as ReviewFlag,
      ]);
      await component.ngOnInit();
      const flag = component.flags()[0];
      expect(flag.type).toBe('alias');
      expect(flag.reason).toBe('No reason provided');
      expect(flag.score).toBe(0);
      expect(flag.authorAlias).toBe('Unknown contributor');
      expect(flag.contentPreview).toBe('');
    });

    it('infers a memory type when no alias was requested', async () => {
      mockLoad([{ id: 'f9', status: 'pending' } as unknown as ReviewFlag]);
      await component.ngOnInit();
      expect(component.flags()[0].type).toBe('memory');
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
  });

  describe('alias actions', () => {
    it('applies an alias in contributor → history → flag order', async () => {
      component.flags.set([aliasFlag]);
      vi.spyOn(defaultBffClient, 'listContributors').mockResolvedValue([
        { id: 'contrib-1', displayAlias: { 'chron-1': 'Auntie' } } as unknown as Contributor,
      ]);
      const calls: string[] = [];
      vi.spyOn(defaultBffClient, 'patch').mockImplementation(async (entity, id, body) => {
        calls.push(`patch:${entity}:${id}`);
        if (entity === 'contributors') {
          expect(body).toEqual({ displayAlias: { 'chron-1': 'Aunt' } });
        }
        return {};
      });
      vi.spyOn(defaultBffClient, 'create').mockImplementation(async (entity, body) => {
        calls.push(`create:${entity}`);
        expect(body).toMatchObject({
          chronicleId: 'chron-1',
          householdId: 'hh-1',
          contributorId: 'contrib-1',
          previousAlias: 'Auntie',
          newAlias: 'Aunt',
          sourceFlagId: 'f2',
        });
        return { id: 'history-1' };
      });
      vi.spyOn(defaultBffClient, 'updateFlagStatus').mockImplementation(async () => {
        calls.push('flag');
        return { ...aliasFlag, status: 'approved' };
      });

      await component.applyAlias(component.flags()[0]);

      expect(calls).toEqual(['patch:contributors:contrib-1', 'create:alias-history', 'flag']);
      expect(component.flags()).toHaveLength(0);
      expect(component.announcement()).toContain('Alias applied');
    });

    it('rolls back the contributor and deletes the history entry when the flag write fails', async () => {
      component.flags.set([aliasFlag]);
      vi.spyOn(defaultBffClient, 'listContributors').mockResolvedValue([
        { id: 'contrib-1', displayAlias: 'Auntie' } as Contributor,
      ]);
      const patch = vi.spyOn(defaultBffClient, 'patch').mockResolvedValue({});
      vi.spyOn(defaultBffClient, 'create').mockResolvedValue({ id: 'history-1' });
      const remove = vi.spyOn(defaultBffClient, 'delete').mockResolvedValue();
      vi.spyOn(defaultBffClient, 'updateFlagStatus').mockRejectedValue(new Error('write failed'));

      await component.applyAlias(component.flags()[0]);

      expect(remove).toHaveBeenCalledWith('alias-history', 'history-1');
      expect(patch).toHaveBeenLastCalledWith('contributors', 'contrib-1', {
        displayAlias: 'Auntie',
      });
      expect(component.flags()).toHaveLength(1);
      expect(component.flags()[0].status).toBe('pending');
      expect(component.error()).toContain('No changes were kept');
    });

    it('aborts without writes when the contributor cannot be found', async () => {
      component.flags.set([aliasFlag]);
      vi.spyOn(defaultBffClient, 'listContributors').mockResolvedValue([]);
      const patch = vi.spyOn(defaultBffClient, 'patch').mockResolvedValue({});
      const create = vi.spyOn(defaultBffClient, 'create').mockResolvedValue({ id: 'history-1' });

      await component.applyAlias(component.flags()[0]);

      expect(patch).not.toHaveBeenCalled();
      expect(create).not.toHaveBeenCalled();
      expect(component.flags()).toHaveLength(1);
      expect(component.error()).toContain('Contributor not found');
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
  });

  describe('template', () => {
    it('renders the empty state when the queue is empty', async () => {
      mockLoad();
      await render();
      expect(fixture.nativeElement.textContent).toContain('All clear');
    });

    it('renders one card per pending flag with type-specific titles', async () => {
      mockLoad([memoryFlag, aliasFlag]);
      await render();
      expect(fixture.nativeElement.querySelectorAll('.flag-card')).toHaveLength(2);
      expect(fixture.nativeElement.textContent).toContain('Memory Flag');
      expect(fixture.nativeElement.textContent).toContain('Alias Request');
    });

    it('renders alias-specific actions and the requested alias', async () => {
      mockLoad([aliasFlag]);
      await render();
      const text = fixture.nativeElement.textContent as string;
      expect(text).toContain('Requested alias:');
      expect(text).toContain('Apply');
      expect(text).toContain('Reject');
      expect(text).not.toContain('Approve');
    });

    it('renders memory-specific actions', async () => {
      mockLoad([memoryFlag]);
      await render();
      const text = fixture.nativeElement.textContent as string;
      expect(text).toContain('Approve');
      expect(text).toContain('Edit');
      expect(text).toContain('Dismiss');
      expect(text).toContain('Hide');
      expect(text).not.toContain('Apply');
    });

    it('disables Apply when the alias request lacks contributor details', async () => {
      mockLoad([{ ...aliasFlag, contributorId: undefined }]);
      await render();
      const apply = Array.from(
        fixture.nativeElement.querySelectorAll('button') as NodeListOf<HTMLButtonElement>,
      ).find((button) => button.textContent?.trim() === 'Apply');
      expect(apply?.disabled).toBe(true);
    });

    it('labels actions with the flag context', async () => {
      mockLoad([memoryFlag]);
      await render();
      expect(
        fixture.nativeElement.querySelector('[aria-label="Approve memory flag from Gaga"]'),
      ).not.toBeNull();
    });

    it('renders the error banner when an action fails', async () => {
      mockLoad([memoryFlag]);
      await render();
      vi.spyOn(defaultBffClient, 'updateFlagStatus').mockRejectedValue(new Error('write failed'));
      await component.resolveMemory(component.flags()[0], 'approved');
      fixture.detectChanges();
      expect(fixture.nativeElement.textContent).toContain('write failed');
    });
  });
});
