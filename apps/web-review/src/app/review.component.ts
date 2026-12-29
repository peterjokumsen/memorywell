import {
  afterNextRender,
  ChangeDetectionStrategy,
  Component,
  computed,
  effect,
  ElementRef,
  inject,
  Injector,
  OnInit,
  signal,
  viewChild,
  viewChildren,
} from '@angular/core';
import { MatButtonModule } from '@angular/material/button';
import { MatDialog } from '@angular/material/dialog';
import { defaultBffClient, toUserFacingMessage } from '@memorywell/ts-lib-api-client';
import type { ReviewFlag } from '@memorywell/ts-lib-domain';
import { ReviewFlagsService, SessionContextService } from '@memorywell/web-lib-auth';
import {
  EmptyStateComponent,
  ErrorStateComponent,
  LoadingStateComponent,
  PageHeaderComponent,
  StatusBannerComponent,
} from '@memorywell/web-lib-ui';
import { firstValueFrom } from 'rxjs';
import { openConfirm } from './review-confirm.dialog';
import { EditFlagDialogData, ReviewEditFlagDialog } from './review-edit-flag.dialog';
import { ReviewFlagCardComponent } from './review-flag-card.component';
import { normalizeFlag, ReviewFlagDocument } from './review-flag.model';
import { ReviewQueueService } from './review-queue.service';

type FlagStatus = ReviewFlag['status'];

const DESTRUCTIVE_MEMORY_STATUSES: ReadonlySet<FlagStatus> = new Set(['hidden', 'dismissed']);

/** Owner review queue: loads pending flags and dispatches review actions. */
@Component({
  selector: 'mw-review',
  standalone: true,
  imports: [
    MatButtonModule,
    PageHeaderComponent,
    StatusBannerComponent,
    EmptyStateComponent,
    ErrorStateComponent,
    LoadingStateComponent,
    ReviewFlagCardComponent,
  ],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <mw-page-header title="Owner & Guardian Review" [subtitle]="subtitle()" />

    <mw-status-banner [message]="error()" tone="error" />

    <p class="sr-only" role="status" aria-live="polite">{{ announcement() }}</p>

    @if (loading()) {
      <div #focusAnchor class="review-focus-anchor" tabindex="-1">
        <mw-loading-state title="Loading review queue…" />
      </div>
    } @else if (loadError()) {
      <div #focusAnchor class="review-focus-anchor" tabindex="-1">
        <mw-error-state
          title="Review queue unavailable"
          [description]="loadError() ?? ''"
          [retryable]="true"
          (retry)="loadQueue()"
        />
      </div>
    } @else if (flags().length === 0) {
      <div #focusAnchor class="review-focus-anchor" tabindex="-1">
        <mw-empty-state
          title="All clear"
          description="There are no pending Guardian flags or alias reviews."
        >
          <button mat-stroked-button type="button" (click)="loadQueue()">Refresh queue</button>
        </mw-empty-state>
      </div>
    } @else {
      <ul class="flag-list" aria-label="Pending review items">
        @for (flag of flags(); track flag.id) {
          <li>
            <mw-review-flag-card
              [flag]="flag"
              [busy]="isBusy(flag)"
              (approve)="resolveMemory(flag, 'approved')"
              (edit)="editReason(flag)"
              (dismiss)="resolveMemory(flag, 'dismissed')"
              (hide)="resolveMemory(flag, 'hidden')"
              (apply)="applyAlias(flag)"
              (reject)="rejectAlias(flag)"
            />
          </li>
        }
      </ul>
    }
  `,
  styles: [
    `
      .sr-only {
        position: absolute;
        width: 1px;
        height: 1px;
        padding: 0;
        margin: -1px;
        overflow: hidden;
        clip: rect(0, 0, 0, 0);
        white-space: nowrap;
        border: 0;
      }
      .flag-list {
        display: flex;
        flex-direction: column;
        gap: 1rem;
        margin: 0;
        padding: 0;
        list-style: none;
      }
      .review-focus-anchor:focus-visible {
        outline: 2px solid currentColor;
        outline-offset: 2px;
      }
    `,
  ],
})
export class ReviewComponent implements OnInit {
  private readonly session = inject(SessionContextService);
  private readonly dialog = inject(MatDialog);
  private readonly queue = inject(ReviewQueueService);
  private readonly reviewFlags = inject(ReviewFlagsService);
  private readonly injector = inject(Injector);
  readonly flagCards = viewChildren(ReviewFlagCardComponent);
  readonly focusAnchor = viewChild<ElementRef<HTMLElement>>('focusAnchor');

  readonly flags = signal<ReviewFlagDocument[]>([]);
  readonly loading = signal(false);
  readonly error = signal<string | null>(null);
  readonly loadError = signal<string | null>(null);
  readonly announcement = signal('');
  readonly busyIds = signal<ReadonlySet<string>>(new Set());

  readonly pendingCount = computed(() => this.flags().length);
  readonly subtitle = computed(() => {
    const base = 'Review flagged memories and alias requests before they appear in the chronicle.';
    return this.loading() ? base : `${base} ${this.pendingCount()} pending.`;
  });

  private loadedHouseholdId: string | null | undefined;
  private loadRequestId = 0;

  constructor() {
    effect(() => {
      const householdId = this.session.activeHouseholdId();
      if (householdId === this.loadedHouseholdId) {
        return;
      }
      this.loadedHouseholdId = householdId;
      void this.loadQueue();
    });
  }

  async ngOnInit(): Promise<void> {
    this.loadedHouseholdId = this.session.activeHouseholdId();
    await this.loadQueue();
  }

  async loadQueue(): Promise<void> {
    const requestId = ++this.loadRequestId;
    const householdId = this.session.activeHouseholdId() ?? undefined;
    this.loading.set(true);
    this.error.set(null);
    this.loadError.set(null);
    try {
      const docs = await defaultBffClient.listFlags(householdId);
      if (requestId !== this.loadRequestId) {
        return;
      }
      this.flags.set(docs.map(normalizeFlag).filter((flag) => flag.status === 'pending'));
    } catch (err) {
      if (requestId !== this.loadRequestId) {
        return;
      }
      this.loadError.set(
        toUserFacingMessage(err, 'We could not load the review queue. Please try again.'),
      );
    } finally {
      if (requestId === this.loadRequestId) {
        this.loading.set(false);
      }
    }
  }

  isBusy(flag: ReviewFlagDocument): boolean {
    return this.busyIds().has(flag.id);
  }

  async resolveMemory(flag: ReviewFlagDocument, status: FlagStatus): Promise<void> {
    if (this.isBusy(flag)) return;
    if (DESTRUCTIVE_MEMORY_STATUSES.has(status)) {
      const confirmed = await this.confirmMemoryAction(flag, status);
      if (!confirmed) {
        return;
      }
    }
    const previousQueue = this.flags();
    this.setBusy(flag.id, true);
    this.error.set(null);
    try {
      await defaultBffClient.updateFlagStatus(flag.id, status);
      this.removeFlag(flag.id);
      this.invalidateReviewCount();
      this.announce(`Memory flag ${status}.`);
    } catch (err) {
      this.flags.set(previousQueue);
      this.error.set(toUserFacingMessage(err, 'We could not update this flag. Please try again.'));
    } finally {
      this.setBusy(flag.id, false);
    }
  }

  private confirmMemoryAction(flag: ReviewFlagDocument, status: FlagStatus): Promise<boolean> {
    if (status === 'hidden') {
      return openConfirm(this.dialog, {
        title: 'Hide this memory from family views?',
        message: `This stronger action hides the memory from ${flag.authorAlias} and marks the flag hidden. Dismissing only closes the flag and leaves the memory in the chronicle.`,
        confirmLabel: 'Hide memory',
        tone: 'danger',
      });
    }
    return openConfirm(this.dialog, {
      title: 'Dismiss this flag?',
      message: `The flag from ${flag.authorAlias} will be closed without hiding the memory from the chronicle.`,
      confirmLabel: 'Dismiss flag',
      tone: 'default',
    });
  }

  async editReason(flag: ReviewFlagDocument): Promise<void> {
    const dialogRef = this.dialog.open<ReviewEditFlagDialog, EditFlagDialogData, string | null>(
      ReviewEditFlagDialog,
      {
        data: { reason: flag.reason, authorAlias: flag.authorAlias },
        autoFocus: 'textarea',
      },
    );
    const reason = (await firstValueFrom(dialogRef.afterClosed()))?.trim();
    if (!reason || reason === flag.reason) {
      return;
    }
    this.setBusy(flag.id, true);
    try {
      await defaultBffClient.patch('flags', flag.id, { reason });
      this.flags.update((items) =>
        items.map((item) => (item.id === flag.id ? { ...item, reason } : item)),
      );
      this.announce('Flag reason updated.');
    } catch (err) {
      this.error.set(
        toUserFacingMessage(err, 'We could not update the flag reason. Please try again.'),
      );
    } finally {
      this.setBusy(flag.id, false);
    }
  }

  async applyAlias(flag: ReviewFlagDocument): Promise<void> {
    if (this.isBusy(flag)) return;
    const previousQueue = this.flags();
    this.setBusy(flag.id, true);
    this.error.set(null);
    try {
      const updated = await this.queue.applyAlias(flag);
      this.removeFlag(flag.id);
      this.invalidateReviewCount();
      this.announce(`Alias applied for ${updated.authorAlias || flag.authorAlias}.`);
    } catch (err) {
      this.flags.set(previousQueue);
      this.error.set(
        toUserFacingMessage(err, 'We could not apply this alias change. Please try again.'),
      );
    } finally {
      this.setBusy(flag.id, false);
    }
  }

  async rejectAlias(flag: ReviewFlagDocument): Promise<void> {
    if (this.isBusy(flag)) return;
    const confirmed = await openConfirm(this.dialog, {
      title: 'Reject this alias request?',
      message: `The alias request from ${flag.authorAlias} will be rejected and the contributor keeps their current alias.`,
      confirmLabel: 'Reject request',
      tone: 'danger',
    });
    if (!confirmed) {
      return;
    }
    const previousQueue = this.flags();
    this.setBusy(flag.id, true);
    this.error.set(null);
    try {
      await defaultBffClient.updateFlagStatus(flag.id, 'dismissed');
      this.removeFlag(flag.id);
      this.invalidateReviewCount();
      this.announce('Alias request rejected.');
    } catch (err) {
      this.flags.set(previousQueue);
      this.error.set(
        toUserFacingMessage(err, 'We could not reject this alias request. Please try again.'),
      );
    } finally {
      this.setBusy(flag.id, false);
    }
  }

  private setBusy(id: string, busy: boolean): void {
    this.busyIds.update((ids) => {
      const next = new Set(ids);
      if (busy) {
        next.add(id);
      } else {
        next.delete(id);
      }
      return next;
    });
  }

  private announce(message: string): void {
    this.announcement.set(message);
  }

  private invalidateReviewCount(): void {
    this.reviewFlags.invalidate(this.session.activeHouseholdId() ?? undefined);
  }

  private removeFlag(id: string): void {
    const index = this.flags().findIndex((flag) => flag.id === id);
    this.flags.update((items) => items.filter((flag) => flag.id !== id));
    afterNextRender(() => this.focusAfterRemoval(index), { injector: this.injector });
  }

  private focusAfterRemoval(index: number): void {
    const cards = this.flagCards();
    const nextCard = cards[Math.min(index, cards.length - 1)];
    if (nextCard) {
      nextCard.focusPrimaryAction();
      return;
    }
    const anchor = this.focusAnchor() as unknown as
      ElementRef<HTMLElement> | HTMLElement | undefined;
    if (!anchor) return;
    const element = 'nativeElement' in anchor ? anchor.nativeElement : anchor;
    element?.focus();
  }
}
