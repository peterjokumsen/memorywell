import {
  ChangeDetectionStrategy,
  Component,
  OnInit,
  computed,
  inject,
  signal,
} from '@angular/core';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatInputModule } from '@angular/material/input';
import { defaultBffClient, toUserFacingMessage } from '@memorywell/ts-lib-api-client';
import type { Memory } from '@memorywell/ts-lib-domain';
import { SessionContextService } from '@memorywell/web-lib-auth';
import {
  EmptyStateComponent,
  MemoryCardComponent,
  PageHeaderComponent,
  StatusBannerComponent,
} from '@memorywell/web-lib-ui';

@Component({
  selector: 'mw-timeline',
  standalone: true,
  imports: [
    MatFormFieldModule,
    MatInputModule,
    PageHeaderComponent,
    StatusBannerComponent,
    EmptyStateComponent,
    MemoryCardComponent,
  ],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <mw-page-header
      title="Chronicle Timeline"
      [subtitle]="'Memories for ' + (session.activeChronicle()?.name ?? 'your chronicle')"
    />

    <mw-status-banner [message]="error()" tone="error" />

    <mat-form-field appearance="outline" class="search-field">
      <mat-label>Filter memories</mat-label>
      <input
        matInput
        placeholder="Search by text, alias, or milestone..."
        [value]="query()"
        (input)="query.set($any($event.target).value)"
      />
    </mat-form-field>

    @if (loading()) {
      <p>Loading timeline…</p>
    } @else if (filteredMemories().length === 0) {
      <mw-empty-state
        title="No memories found"
        description="Capture a text, photo, or voice memory to begin this chronicle."
      />
    } @else {
      <div class="timeline-list">
        @for (memory of filteredMemories(); track memory.id) {
          <mw-memory-card [memory]="memory" />
        }
      </div>
    }
  `,
  styles: [
    `
      .search-field {
        width: 100%;
        max-width: 420px;
        margin-bottom: var(--mw-space-4);
      }
      .timeline-list {
        display: flex;
        flex-direction: column;
        gap: var(--mw-space-4);
      }
    `,
  ],
})
export class TimelineComponent implements OnInit {
  readonly session = inject(SessionContextService);
  readonly memories = signal<Memory[]>([]);
  readonly query = signal('');
  readonly loading = signal(false);
  readonly error = signal<string | null>(null);

  readonly filteredMemories = computed(() => {
    const q = this.query().trim().toLowerCase();
    if (!q) return this.memories();
    return this.memories().filter(
      (m) =>
        m.text.toLowerCase().includes(q) ||
        m.authorAlias.toLowerCase().includes(q) ||
        (m.milestoneChapter ?? '').toLowerCase().includes(q),
    );
  });

  async ngOnInit(): Promise<void> {
    const chronicleId = this.session.activeChronicleId();
    if (!chronicleId) return;
    this.loading.set(true);
    try {
      this.memories.set(await defaultBffClient.listMemories(chronicleId));
    } catch (err) {
      this.error.set(toUserFacingMessage(err, 'We could not load the timeline. Please try again.'));
    } finally {
      this.loading.set(false);
    }
  }
}
