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
import { filterVisibleMemories, type Memory } from '@memorywell/ts-lib-domain';
import { AuthService, SessionContextService } from '@memorywell/web-lib-auth';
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
    <mw-status-banner [message]="feedback()" tone="success" />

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
          <mw-memory-card
            [memory]="memory"
            [canTogglePrivacy]="canManagePrivacy()"
            (togglePrivacy)="toggleMemoryPrivacy($event)"
          />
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
  readonly auth = inject(AuthService);
  readonly memories = signal<Memory[]>([]);
  readonly query = signal('');
  readonly loading = signal(false);
  readonly error = signal<string | null>(null);
  readonly feedback = signal<string | null>(null);
  readonly canManagePrivacy = this.auth.isOwner;

  readonly filteredMemories = computed(() => {
    const visible = filterVisibleMemories(
      this.memories(),
      this.auth.currentRole(),
      this.auth.principal()?.userId,
    );
    const q = this.query().trim().toLowerCase();
    if (!q) return visible;
    return visible.filter(
      (m) =>
        m.text.toLowerCase().includes(q) ||
        m.authorAlias.toLowerCase().includes(q) ||
        (m.milestoneChapter ?? '').toLowerCase().includes(q),
    );
  });

  async toggleMemoryPrivacy(memory: Memory): Promise<void> {
    if (!this.auth.isOwner()) return;
    this.error.set(null);
    this.feedback.set(null);
    try {
      const updated = await defaultBffClient.updateMemoryPrivacy(
        memory.id,
        !(memory.isPrivate ?? false),
      );
      this.memories.update((items) =>
        items.map((item) => (item.id === memory.id ? { ...item, ...updated } : item)),
      );
      this.feedback.set(updated.isPrivate ? 'Memory marked private.' : 'Memory made public.');
    } catch (err) {
      this.error.set(
        toUserFacingMessage(err, 'We could not update this memory. Please try again.'),
      );
    }
  }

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
