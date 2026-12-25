import {
  ChangeDetectionStrategy,
  Component,
  ElementRef,
  computed,
  input,
  output,
  viewChild,
} from '@angular/core';
import { MatButtonModule } from '@angular/material/button';
import { MatCardModule } from '@angular/material/card';
import {
  ContributorAvatarComponent,
  StatusBadgeComponent,
  formatReadableDate,
  type StatusBadgeTone,
} from '@memorywell/web-lib-ui';
import {
  canApplyAlias,
  flagStatusLabel,
  isPotentialDuplicate,
  type ReviewFlagDocument,
} from './review-flag.model';

/** One review item: a flagged memory or an alias request, with its actions. */
@Component({
  selector: 'mw-review-flag-card',
  standalone: true,
  imports: [MatButtonModule, MatCardModule, ContributorAvatarComponent, StatusBadgeComponent],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <mat-card appearance="outlined" class="flag-card" [attr.aria-busy]="busy()">
      <mat-card-header class="flag-header">
        <mw-contributor-avatar [name]="flag().authorAlias" />
        <div class="flag-heading">
          <p class="flag-kicker">
            {{ flag().type === 'alias' ? 'Alias Request' : 'Memory Flag' }}
          </p>
          <h2 mat-card-title class="flag-title">
            {{
              flag().type === 'alias'
                ? 'Alias request from ' + flag().authorAlias
                : 'Memory from ' + flag().authorAlias
            }}
          </h2>
          <p class="flag-subtitle">
            @if (flag().type === 'alias') {
              Requested change: {{ flag().authorAlias }} → {{ flag().requestedAlias }}
            } @else {
              Shared on {{ dateLabel() }}
            }
          </p>
        </div>
        <mw-status-badge
          class="flag-status"
          [label]="busy() ? 'Working…' : statusLabel()"
          [tone]="statusTone()"
        />
      </mat-card-header>
      <mat-card-content class="flag-content">
        <section class="reason-block" aria-label="Why this needs attention">
          <h3>Why this needs your attention</h3>
          <p class="reason">{{ flag().reason }}</p>
          @if (flag().score > 0) {
            <details class="technical-details">
              <summary>Technical details</summary>
              <p>Duplicate check confidence: {{ scorePercent() }} (score {{ flag().score }})</p>
            </details>
          }
        </section>

        @if (flag().type === 'alias') {
          <section class="alias-change" aria-label="Requested alias change">
            <h3>Alias change</h3>
            <p class="alias-pair">
              <span class="alias-current">{{ flag().authorAlias }}</span>
              <span class="alias-arrow" aria-hidden="true">→</span>
              <span class="alias-requested">
                {{ flag().requestedAlias || 'No new alias provided' }}
              </span>
            </p>
            <p class="flag-hint">
              Applying updates the contributor's alias for this chronicle. Rejecting keeps their
              current alias and closes this request.
            </p>
          </section>
        } @else {
          <section class="memory-block" aria-label="Memory shared">
            <h3>Memory shared</h3>
            @if (flag().contentPreview) {
              <p class="preview">{{ flag().contentPreview }}</p>
            } @else {
              <p class="flag-hint">No memory text was included with this flag.</p>
            }

            @if (isDuplicate()) {
              <section class="duplicate-panel" aria-label="Possible duplicate comparison">
                <h3>Possible duplicate</h3>
                <div class="duplicate-grid">
                  <article>
                    <h4>This memory</h4>
                    <p>{{ flag().contentPreview || 'Memory preview unavailable.' }}</p>
                    <p class="item-meta">From {{ flag().authorAlias }}</p>
                  </article>
                  @if (flag().duplicateCandidate; as candidate) {
                    <article>
                      <h4>Possible match</h4>
                      @if (candidate.text) {
                        <p>{{ candidate.text }}</p>
                      } @else {
                        <p>Candidate details were limited in this flag.</p>
                      }
                      @if (candidate.authorAlias) {
                        <p class="item-meta">From {{ candidate.authorAlias }}</p>
                      }
                      @if (candidate.date) {
                        <p class="item-meta">{{ formatDate(candidate.date) }}</p>
                      }
                    </article>
                  } @else {
                    <article class="unavailable-context">
                      <h4>Match details unavailable</h4>
                      <p>
                        Matching memory details aren't included with this flag. Review the memory
                        preview and contributor above; no match is assumed.
                      </p>
                    </article>
                  }
                </div>
              </section>
            }
          </section>
        }

        <p class="action-guide">
          @if (flag().type === 'alias') {
            Apply updates the alias for this chronicle. Reject closes the request and keeps the
            current alias.
          } @else {
            Approve keeps the memory visible and closes the flag. Edit reason updates this review
            note. Dismiss closes the flag without hiding the memory. Hide removes the memory from
            family views.
          }
        </p>
      </mat-card-content>
      <mat-card-actions class="flag-actions">
        @if (flag().type === 'alias') {
          <button
            #primaryAction
            mat-flat-button
            color="primary"
            type="button"
            [attr.aria-label]="
              'Apply alias ' + (flag().requestedAlias ?? '') + ' for ' + flag().authorAlias
            "
            [disabled]="busy() || !canApply()"
            (click)="apply.emit()"
          >
            Apply alias
          </button>
          <button
            mat-stroked-button
            color="warn"
            type="button"
            [attr.aria-label]="'Reject alias request from ' + flag().authorAlias"
            [disabled]="busy()"
            (click)="reject.emit()"
          >
            Reject request
          </button>
        } @else {
          <button
            #primaryAction
            mat-flat-button
            color="primary"
            type="button"
            [attr.aria-label]="'Approve memory flag from ' + flag().authorAlias"
            [disabled]="busy()"
            (click)="approve.emit()"
          >
            Approve &amp; keep
          </button>
          <button
            mat-stroked-button
            type="button"
            [attr.aria-label]="'Edit reason for memory flag from ' + flag().authorAlias"
            [disabled]="busy()"
            (click)="edit.emit()"
          >
            Edit reason
          </button>
          <button
            mat-stroked-button
            type="button"
            [attr.aria-label]="'Dismiss memory flag from ' + flag().authorAlias"
            [disabled]="busy()"
            (click)="dismiss.emit()"
          >
            Dismiss flag
          </button>
          <button
            mat-stroked-button
            color="warn"
            type="button"
            [attr.aria-label]="'Hide memory flag from ' + flag().authorAlias"
            [disabled]="busy()"
            (click)="hide.emit()"
          >
            Hide memory
          </button>
        }
      </mat-card-actions>
    </mat-card>
  `,
  styles: [
    `
      .flag-card {
        border: 1px solid var(--mw-border);
        border-radius: var(--mw-radius-card);
        background: var(--mw-surface);
        box-shadow: var(--mw-elevation-1);
        overflow-wrap: anywhere;
      }
      .flag-header {
        display: flex;
        flex-wrap: wrap;
        align-items: flex-start;
        gap: var(--mw-space-3);
        padding: var(--mw-space-4) var(--mw-space-4) 0;
      }
      .flag-heading {
        flex: 1 1 14rem;
        min-width: 0;
      }
      .flag-kicker {
        margin: 0 0 var(--mw-space-1);
        color: var(--mw-primary);
        font-size: var(--mw-font-size-xs);
        font-weight: var(--mw-font-weight-semibold);
        letter-spacing: var(--mw-letter-spacing-wide);
        text-transform: uppercase;
      }
      .flag-title {
        margin: 0;
        font-size: var(--mw-font-size-lg);
        font-weight: var(--mw-font-weight-semibold);
      }
      .flag-subtitle {
        margin: var(--mw-space-1) 0 0;
        color: var(--mw-text-muted);
        font-size: var(--mw-font-size-sm);
      }
      .flag-status {
        flex: 0 0 auto;
      }
      .flag-content {
        display: flex;
        flex-direction: column;
        gap: var(--mw-space-4);
        padding-top: var(--mw-space-4);
      }
      h3 {
        margin: 0 0 var(--mw-space-2);
        font-family: var(--mw-font-display);
        font-size: var(--mw-font-size-md);
      }
      h4 {
        margin: 0 0 var(--mw-space-2);
        font-size: var(--mw-font-size-sm);
      }
      p {
        margin: 0;
        line-height: var(--mw-line-height-normal);
      }
      .reason {
        font-weight: var(--mw-font-weight-medium);
      }
      .technical-details {
        margin-top: var(--mw-space-2);
        color: var(--mw-text-muted);
        font-size: var(--mw-font-size-sm);
      }
      .technical-details summary {
        min-height: 32px;
        cursor: pointer;
      }
      .preview {
        padding: var(--mw-space-3);
        border-left: 3px solid var(--mw-primary);
        border-radius: var(--mw-radius-sm);
        background: var(--mw-surface-variant);
        font-size: var(--mw-font-size-lg);
        line-height: var(--mw-line-height-relaxed);
      }
      .flag-hint {
        margin-top: var(--mw-space-2);
        color: var(--mw-text-muted);
        font-size: var(--mw-font-size-sm);
      }
      .alias-pair {
        display: flex;
        flex-wrap: wrap;
        align-items: center;
        gap: var(--mw-space-2);
        padding: var(--mw-space-3);
        border: 1px solid var(--mw-border);
        border-radius: var(--mw-radius-md);
        background: var(--mw-surface-variant);
      }
      .alias-current {
        text-decoration: line-through;
        color: var(--mw-text-muted);
      }
      .alias-requested {
        font-weight: var(--mw-font-weight-semibold);
        color: var(--mw-primary);
      }
      .duplicate-panel {
        margin-top: var(--mw-space-3);
        padding: var(--mw-space-3);
        border: 1px solid var(--mw-border);
        border-radius: var(--mw-radius-md);
        background: var(--mw-bg);
      }
      .duplicate-grid {
        display: grid;
        grid-template-columns: repeat(auto-fit, minmax(min(14rem, 100%), 1fr));
        gap: var(--mw-space-3);
      }
      .duplicate-grid article {
        min-width: 0;
        padding: var(--mw-space-3);
        border: 1px solid var(--mw-border);
        border-radius: var(--mw-radius-sm);
        background: var(--mw-surface);
      }
      .unavailable-context {
        border-style: dashed !important;
      }
      .item-meta {
        margin-top: var(--mw-space-2);
        color: var(--mw-text-muted);
        font-size: var(--mw-font-size-sm);
      }
      .action-guide {
        color: var(--mw-text-muted);
        font-size: var(--mw-font-size-sm);
      }
      .flag-actions {
        display: flex;
        flex-wrap: wrap;
        gap: var(--mw-space-2);
        padding: var(--mw-space-3) var(--mw-space-4) var(--mw-space-4);
      }
      .flag-actions button {
        min-height: var(--mw-touch-target);
      }
    `,
  ],
})
export class ReviewFlagCardComponent {
  private readonly primaryAction = viewChild<ElementRef<HTMLButtonElement>>('primaryAction');

  readonly flag = input.required<ReviewFlagDocument>();
  readonly busy = input(false);

  readonly approve = output<void>();
  readonly edit = output<void>();
  readonly dismiss = output<void>();
  readonly hide = output<void>();
  readonly apply = output<void>();
  readonly reject = output<void>();

  readonly statusLabel = computed(() => flagStatusLabel(this.flag()));
  readonly statusTone = computed<StatusBadgeTone>(() => {
    switch (this.flag().status) {
      case 'approved':
        return 'success';
      case 'hidden':
      case 'dismissed':
        return 'neutral';
      default:
        return 'warning';
    }
  });
  readonly canApply = computed(() => canApplyAlias(this.flag()));
  readonly isDuplicate = computed(() => isPotentialDuplicate(this.flag()));
  readonly dateLabel = computed(() => formatReadableDate(this.flag().timestamp));
  readonly scorePercent = computed(() => `${Math.round(this.flag().score * 100)}%`);

  formatDate(value: string): string {
    return formatReadableDate(value);
  }

  focusPrimaryAction(): void {
    const target = this.primaryAction() as unknown as
      ElementRef<HTMLButtonElement> | HTMLButtonElement | undefined;
    if (!target) return;
    const element = 'nativeElement' in target ? target.nativeElement : target;
    element?.focus();
  }
}
