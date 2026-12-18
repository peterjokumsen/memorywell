import {
  ChangeDetectionStrategy,
  Component,
  ElementRef,
  OnInit,
  computed,
  inject,
  signal,
} from '@angular/core';
import { MatButtonModule } from '@angular/material/button';
import { MatCardModule } from '@angular/material/card';
import { MatChipsModule } from '@angular/material/chips';
import { MatDialog } from '@angular/material/dialog';
import { defaultBffClient } from '@memorywell/ts-lib-api-client';
import type { ReviewFlag } from '@memorywell/ts-lib-domain';
import { SessionContextService } from '@memorywell/web-lib-auth';
import {
  EmptyStateComponent,
  PageHeaderComponent,
  StatusBannerComponent,
} from '@memorywell/web-lib-ui';
import { firstValueFrom } from 'rxjs';
import { ConfirmDialogData, ReviewConfirmDialog } from './review-confirm.dialog';
import { EditFlagDialogData, ReviewEditFlagDialog } from './review-edit-flag.dialog';

type FlagStatus = ReviewFlag['status'];

/**
 * A flag document as stored in Cosmos: the domain model plus the document
 * fields the BFF keeps alongside it. Everything past `ReviewFlag` is optional
 * because the BFF returns untyped documents.
 */
interface ReviewFlagDocument extends ReviewFlag {
  chronicleId?: string;
  householdId?: string;
  contributorId?: string;
}

/** Contributor document shape relevant to an alias apply (displayAlias is a per-chronicle map or a plain string). */
interface ContributorDocument {
  id: string;
  displayAlias?: string | Record<string, string>;
}

const DESTRUCTIVE_MEMORY_STATUSES: ReadonlySet<FlagStatus> = new Set(['hidden', 'dismissed']);

function normalizeFlag(doc: ReviewFlagDocument): ReviewFlagDocument {
  const requestedAlias = doc.requestedAlias?.trim();
  return {
    ...doc,
    type: doc.type ?? (requestedAlias ? 'alias' : 'memory'),
    reason: doc.reason ?? 'No reason provided',
    score: typeof doc.score === 'number' ? doc.score : 0,
    authorAlias: doc.authorAlias ?? 'Unknown contributor',
    contentPreview: doc.contentPreview ?? '',
    status: doc.status ?? 'pending',
    timestamp: doc.timestamp ?? '',
  };
}

function flagStatusLabel(flag: ReviewFlagDocument): string {
  switch (flag.status) {
    case 'approved':
      return flag.type === 'alias' ? 'Applied' : 'Approved';
    case 'dismissed':
      return flag.type === 'alias' ? 'Rejected' : 'Dismissed';
    case 'hidden':
      return 'Hidden';
    default:
      return 'Pending';
  }
}

function messageFor(err: unknown, fallback: string): string {
  return err instanceof Error && err.message ? `${fallback}: ${err.message}` : fallback;
}

/** Merge a new alias into a contributor's displayAlias value (plain string or per-chronicle map). */
function withAlias(current: unknown, chronicleId: string | undefined, alias: string): unknown {
  if (current && typeof current === 'object') {
    return { ...(current as Record<string, string>), [chronicleId ?? '']: alias };
  }
  return alias;
}

@Component({
  selector: 'mw-review',
  standalone: true,
  imports: [
    MatButtonModule,
    MatCardModule,
    MatChipsModule,
    PageHeaderComponent,
    StatusBannerComponent,
    EmptyStateComponent,
  ],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <mw-page-header title="Owner & Guardian Review" [subtitle]="subtitle()" />

    <mw-status-banner [message]="error()" tone="error" />

    <p class="sr-only" role="status" aria-live="polite">{{ announcement() }}</p>

    @if (loading()) {
      <p data-review-focus-anchor tabindex="-1">Loading review queue…</p>
    } @else if (flags().length === 0) {
      <div data-review-focus-anchor tabindex="-1">
        <mw-empty-state
          title="All clear"
          description="There are no pending Guardian flags or alias reviews."
        />
      </div>
    } @else {
      <ul class="flag-list" aria-label="Pending review items">
        @for (flag of flags(); track flag.id) {
          <li>
            <mat-card appearance="outlined" class="flag-card">
              <mat-card-header>
                <h2 mat-card-title class="flag-title">
                  {{ flag.type === 'alias' ? 'Alias Request' : 'Memory Flag' }} ·
                  {{ flag.authorAlias }}
                </h2>
                <mat-card-subtitle>
                  {{ flag.reason }}
                  @if (flag.score) {
                    (score {{ flag.score }})
                  }
                </mat-card-subtitle>
              </mat-card-header>
              <mat-card-content>
                @if (flag.contentPreview) {
                  <p class="preview">{{ flag.contentPreview }}</p>
                }
                @if (flag.type === 'alias' && flag.requestedAlias) {
                  <p class="requested-alias">
                    Requested alias: <strong>{{ flag.requestedAlias }}</strong>
                  </p>
                }
                <mat-chip [attr.aria-label]="'Status: ' + statusLabel(flag)">{{
                  statusLabel(flag)
                }}</mat-chip>
              </mat-card-content>
              <mat-card-actions>
                @if (flag.type === 'alias') {
                  <button
                    mat-flat-button
                    color="primary"
                    type="button"
                    data-flag-primary-action
                    [attr.aria-label]="
                      'Apply alias ' + (flag.requestedAlias ?? '') + ' for ' + flag.authorAlias
                    "
                    [disabled]="isBusy(flag) || !canApplyAlias(flag)"
                    (click)="applyAlias(flag)"
                  >
                    Apply
                  </button>
                  <button
                    mat-stroked-button
                    type="button"
                    [attr.aria-label]="'Reject alias request from ' + flag.authorAlias"
                    [disabled]="isBusy(flag)"
                    (click)="rejectAlias(flag)"
                  >
                    Reject
                  </button>
                } @else {
                  <button
                    mat-flat-button
                    color="primary"
                    type="button"
                    data-flag-primary-action
                    [attr.aria-label]="'Approve memory flag from ' + flag.authorAlias"
                    [disabled]="isBusy(flag)"
                    (click)="resolveMemory(flag, 'approved')"
                  >
                    Approve
                  </button>
                  <button
                    mat-stroked-button
                    type="button"
                    [attr.aria-label]="'Edit reason for memory flag from ' + flag.authorAlias"
                    [disabled]="isBusy(flag)"
                    (click)="editReason(flag)"
                  >
                    Edit
                  </button>
                  <button
                    mat-stroked-button
                    type="button"
                    [attr.aria-label]="'Dismiss memory flag from ' + flag.authorAlias"
                    [disabled]="isBusy(flag)"
                    (click)="resolveMemory(flag, 'dismissed')"
                  >
                    Dismiss
                  </button>
                  <button
                    mat-button
                    color="warn"
                    type="button"
                    [attr.aria-label]="'Hide memory flag from ' + flag.authorAlias"
                    [disabled]="isBusy(flag)"
                    (click)="resolveMemory(flag, 'hidden')"
                  >
                    Hide
                  </button>
                }
              </mat-card-actions>
            </mat-card>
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
      .flag-card {
        border-radius: var(--mw-radius-card);
      }
      .flag-title {
        margin: 0;
        font-size: 1.1rem;
      }
      .preview {
        margin: 0 0 0.5rem;
      }
      .requested-alias {
        margin: 0 0 0.5rem;
      }
      mat-card-actions {
        display: flex;
        flex-wrap: wrap;
        gap: 0.5rem;
        padding: 0.75rem 1rem;
      }
      [data-review-focus-anchor]:focus-visible {
        outline: 2px solid currentColor;
        outline-offset: 2px;
      }
    `,
  ],
})
export class ReviewComponent implements OnInit {
  private readonly session = inject(SessionContextService);
  private readonly dialog = inject(MatDialog);
  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef);

  readonly flags = signal<ReviewFlagDocument[]>([]);
  readonly loading = signal(false);
  readonly error = signal<string | null>(null);
  readonly announcement = signal('');
  readonly busyIds = signal<ReadonlySet<string>>(new Set());

  readonly pendingCount = computed(() => this.flags().length);
  readonly subtitle = computed(() => {
    const base = 'Review flagged memories and alias requests before they appear in the chronicle.';
    return this.loading() ? base : `${base} ${this.pendingCount()} pending.`;
  });

  async ngOnInit(): Promise<void> {
    await this.loadQueue();
  }

  async loadQueue(): Promise<void> {
    this.loading.set(true);
    this.error.set(null);
    try {
      const householdId = this.session.activeHouseholdId() ?? undefined;
      const docs = await defaultBffClient.listFlags(householdId);
      this.flags.set(docs.map(normalizeFlag).filter((flag) => flag.status === 'pending'));
    } catch (err) {
      this.error.set(messageFor(err, 'Failed to load review queue'));
    } finally {
      this.loading.set(false);
    }
  }

  isBusy(flag: ReviewFlagDocument): boolean {
    return this.busyIds().has(flag.id);
  }

  canApplyAlias(flag: ReviewFlagDocument): boolean {
    return Boolean(flag.contributorId) && Boolean(flag.requestedAlias);
  }

  async resolveMemory(flag: ReviewFlagDocument, status: FlagStatus): Promise<void> {
    if (DESTRUCTIVE_MEMORY_STATUSES.has(status)) {
      const verb = status === 'hidden' ? 'Hide' : 'Dismiss';
      const confirmed = await this.confirmAction(
        `${verb} this memory flag?`,
        `The flag from ${flag.authorAlias} will be marked as ${status}.`,
        verb,
      );
      if (!confirmed) {
        return;
      }
    }
    const previousStatus = flag.status;
    this.setFlagStatus(flag.id, status);
    this.setBusy(flag.id, true);
    try {
      await defaultBffClient.updateFlagStatus(flag.id, status);
      this.removeFlag(flag.id);
      this.announce(`Memory flag ${status}.`);
    } catch (err) {
      this.setFlagStatus(flag.id, previousStatus);
      this.error.set(messageFor(err, 'Failed to update flag'));
    } finally {
      this.setBusy(flag.id, false);
    }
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
      this.error.set(messageFor(err, 'Failed to update flag reason'));
    } finally {
      this.setBusy(flag.id, false);
    }
  }

  async applyAlias(flag: ReviewFlagDocument): Promise<void> {
    const contributorId = flag.contributorId;
    const requestedAlias = flag.requestedAlias;
    if (!contributorId || !requestedAlias) {
      return;
    }
    this.setBusy(flag.id, true);
    this.error.set(null);
    const chronicleId = flag.chronicleId ?? this.session.activeChronicleId() ?? undefined;
    const householdId = this.session.activeHouseholdId() ?? flag.householdId;
    let contributorUpdated = false;
    let previousDisplayAlias: unknown;
    let historyId: string | null = null;
    try {
      const contributor = householdId
        ? ((await defaultBffClient.listContributors(householdId)).find(
            (item) => item.id === contributorId,
          ) as ContributorDocument | undefined)
        : undefined;
      if (!contributor) {
        throw new Error('Contributor not found in the active household');
      }
      previousDisplayAlias = contributor.displayAlias;
      const previousAlias =
        previousDisplayAlias && typeof previousDisplayAlias === 'object'
          ? (previousDisplayAlias as Record<string, string>)[chronicleId ?? '']
          : previousDisplayAlias;

      await defaultBffClient.patch('contributors', contributorId, {
        displayAlias: withAlias(previousDisplayAlias, chronicleId, requestedAlias),
      });
      contributorUpdated = true;

      const history = await defaultBffClient.create<{ id: string }>('alias-history', {
        chronicleId,
        householdId,
        contributorId,
        previousAlias,
        newAlias: requestedAlias,
        sourceFlagId: flag.id,
        changedAt: new Date().toISOString(),
      });
      historyId = history.id;

      await defaultBffClient.updateFlagStatus(flag.id, 'approved');
      this.removeFlag(flag.id);
      this.announce(`Alias applied for ${flag.authorAlias}.`);
    } catch (err) {
      const rollbackFailed = await this.rollbackAliasApply(
        contributorId,
        contributorUpdated,
        previousDisplayAlias,
        historyId,
      );
      this.error.set(
        messageFor(err, 'Failed to apply alias') +
          (rollbackFailed ? ' Some changes could not be rolled back.' : ' No changes were kept.'),
      );
    } finally {
      this.setBusy(flag.id, false);
    }
  }

  async rejectAlias(flag: ReviewFlagDocument): Promise<void> {
    const confirmed = await this.confirmAction(
      'Reject this alias request?',
      `The alias request from ${flag.authorAlias} will be rejected.`,
      'Reject',
    );
    if (!confirmed) {
      return;
    }
    const previousStatus = flag.status;
    this.setFlagStatus(flag.id, 'dismissed');
    this.setBusy(flag.id, true);
    try {
      await defaultBffClient.updateFlagStatus(flag.id, 'dismissed');
      this.removeFlag(flag.id);
      this.announce('Alias request rejected.');
    } catch (err) {
      this.setFlagStatus(flag.id, previousStatus);
      this.error.set(messageFor(err, 'Failed to reject alias request'));
    } finally {
      this.setBusy(flag.id, false);
    }
  }

  statusLabel(flag: ReviewFlagDocument): string {
    return flagStatusLabel(flag);
  }

  private async rollbackAliasApply(
    contributorId: string,
    contributorUpdated: boolean,
    previousDisplayAlias: unknown,
    historyId: string | null,
  ): Promise<boolean> {
    let failed = false;
    if (historyId) {
      try {
        await defaultBffClient.delete('alias-history', historyId);
      } catch {
        failed = true;
      }
    }
    if (contributorUpdated) {
      try {
        await defaultBffClient.patch('contributors', contributorId, {
          displayAlias: previousDisplayAlias ?? null,
        });
      } catch {
        failed = true;
      }
    }
    return failed;
  }

  private async confirmAction(
    title: string,
    message: string,
    confirmLabel: string,
  ): Promise<boolean> {
    const dialogRef = this.dialog.open<ReviewConfirmDialog, ConfirmDialogData, boolean>(
      ReviewConfirmDialog,
      { data: { title, message, confirmLabel }, autoFocus: 'first-tabbable' },
    );
    return (await firstValueFrom(dialogRef.afterClosed())) === true;
  }

  private setFlagStatus(id: string, status: FlagStatus): void {
    this.flags.update((items) =>
      items.map((item) => (item.id === id ? { ...item, status } : item)),
    );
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

  private removeFlag(id: string): void {
    const index = this.flags().findIndex((flag) => flag.id === id);
    this.flags.update((items) => items.filter((flag) => flag.id !== id));
    queueMicrotask(() => this.focusAfterRemoval(index));
  }

  private focusAfterRemoval(index: number): void {
    const element = this.host.nativeElement;
    const actions = element.querySelectorAll<HTMLElement>('[data-flag-primary-action]');
    const target =
      actions[Math.min(index, actions.length - 1)] ??
      element.querySelector<HTMLElement>('[data-review-focus-anchor]');
    target?.focus();
  }
}
