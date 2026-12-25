import {
  ChangeDetectionStrategy,
  Component,
  computed,
  ElementRef,
  input,
  output,
  viewChild,
} from '@angular/core';
import { MatButtonModule } from '@angular/material/button';
import { MatCardModule } from '@angular/material/card';
import { MatChipsModule } from '@angular/material/chips';
import { canApplyAlias, flagStatusLabel, ReviewFlagDocument } from './review-flag.model';

/** One review item: a flagged memory or an alias request, with its actions. */
@Component({
  selector: 'mw-review-flag-card',
  standalone: true,
  imports: [MatButtonModule, MatCardModule, MatChipsModule],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <mat-card appearance="outlined" class="flag-card" [attr.aria-busy]="busy()">
      <mat-card-header>
        <h2 mat-card-title class="flag-title">
          {{ flag().type === 'alias' ? 'Alias Request' : 'Memory Flag' }} ·
          {{ flag().authorAlias }}
        </h2>
        <mat-card-subtitle>
          {{ flag().reason }}
          @if (flag().score) {
            (score {{ flag().score }})
          }
        </mat-card-subtitle>
      </mat-card-header>
      <mat-card-content>
        @if (flag().contentPreview) {
          <p class="preview">{{ flag().contentPreview }}</p>
        }
        @if (flag().type === 'alias' && flag().requestedAlias) {
          <p class="requested-alias">
            Requested alias: <strong>{{ flag().requestedAlias }}</strong>
          </p>
        }
        <mat-chip [attr.aria-label]="'Status: ' + (busy() ? 'Working' : statusLabel())">
          {{ busy() ? 'Working…' : statusLabel() }}
        </mat-chip>
      </mat-card-content>
      <mat-card-actions>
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
            Apply
          </button>
          <button
            mat-stroked-button
            type="button"
            [attr.aria-label]="'Reject alias request from ' + flag().authorAlias"
            [disabled]="busy()"
            (click)="reject.emit()"
          >
            Reject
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
            Approve
          </button>
          <button
            mat-stroked-button
            type="button"
            [attr.aria-label]="'Edit reason for memory flag from ' + flag().authorAlias"
            [disabled]="busy()"
            (click)="edit.emit()"
          >
            Edit
          </button>
          <button
            mat-stroked-button
            type="button"
            [attr.aria-label]="'Dismiss memory flag from ' + flag().authorAlias"
            [disabled]="busy()"
            (click)="dismiss.emit()"
          >
            Dismiss
          </button>
          <button
            mat-button
            color="warn"
            type="button"
            [attr.aria-label]="'Hide memory flag from ' + flag().authorAlias"
            [disabled]="busy()"
            (click)="hide.emit()"
          >
            Hide
          </button>
        }
      </mat-card-actions>
    </mat-card>
  `,
  styles: [
    `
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
  readonly canApply = computed(() => canApplyAlias(this.flag()));

  focusPrimaryAction(): void {
    const target = this.primaryAction() as unknown as
      ElementRef<HTMLButtonElement> | HTMLButtonElement | undefined;
    if (!target) return;
    const element = 'nativeElement' in target ? target.nativeElement : target;
    element?.focus();
  }
}
