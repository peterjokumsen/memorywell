import {
  ChangeDetectionStrategy,
  Component,
  OnInit,
  computed,
  effect,
  inject,
  signal,
  untracked,
} from '@angular/core';
import { MatButtonModule } from '@angular/material/button';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatInputModule } from '@angular/material/input';
import { MatSelectModule } from '@angular/material/select';
import { RouterLink } from '@angular/router';
import { defaultBffClient, toUserFacingMessage } from '@memorywell/ts-lib-api-client';
import { canContribute, filterVisibleMemories, type Memory } from '@memorywell/ts-lib-domain';
import { AuthService, SessionContextService } from '@memorywell/web-lib-auth';
import {
  EmptyStateComponent,
  ErrorStateComponent,
  LoadingStateComponent,
  MemoryCardComponent,
  PageHeaderComponent,
  StatusBannerComponent,
} from '@memorywell/web-lib-ui';

type MemoryTypeFilter = 'all' | 'text' | 'voice' | 'photo';

interface TimelineGroup {
  key: string;
  label: string;
  memories: Memory[];
}

const MONTH_NAMES = [
  'January',
  'February',
  'March',
  'April',
  'May',
  'June',
  'July',
  'August',
  'September',
  'October',
  'November',
  'December',
] as const;

function monthKeyFor(memory: Memory): string {
  const match = /^(\d{4})-(\d{2})/.exec((memory.date ?? '').trim());
  if (!match) return 'undated';
  const month = Number(match[2]);
  if (month < 1 || month > 12) return 'undated';
  return `${match[1]}-${match[2]}`;
}

function monthLabelFor(key: string): string {
  if (key === 'undated') return 'Undated memories';
  const [year, month] = key.split('-');
  const index = Number(month) - 1;
  return `${MONTH_NAMES[index] ?? month} ${year}`;
}

function memoryMatchesType(memory: Memory, filter: MemoryTypeFilter): boolean {
  if (filter === 'all') return true;
  const hasVoice = Boolean(memory.hasAudio || memory.audioDuration);
  const hasPhoto = Boolean(memory.photoUrl);
  if (filter === 'voice') return hasVoice;
  if (filter === 'photo') return hasPhoto;
  return !hasVoice && !hasPhoto;
}

@Component({
  selector: 'mw-timeline',
  standalone: true,
  imports: [
    MatButtonModule,
    MatFormFieldModule,
    MatInputModule,
    MatSelectModule,
    RouterLink,
    PageHeaderComponent,
    StatusBannerComponent,
    EmptyStateComponent,
    ErrorStateComponent,
    LoadingStateComponent,
    MemoryCardComponent,
  ],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <mw-page-header [title]="title()" [subtitle]="subtitle()" />

    <mw-status-banner
      [message]="actionError() ?? feedback()"
      [tone]="actionError() ? 'error' : 'success'"
    />

    @if (!hasChronicle()) {
      <mw-empty-state
        title="Choose a chronicle"
        description="Open your family dashboard and select a child's chronicle to revisit their memories."
      >
        <a mat-flat-button color="primary" routerLink="/dashboard">Open dashboard</a>
      </mw-empty-state>
    } @else {
      <section class="timeline-filters" aria-label="Find memories">
        <mat-form-field appearance="outline" class="search-field">
          <mat-label>Search memories</mat-label>
          <input
            matInput
            placeholder="Search by text, alias, or milestone..."
            [value]="query()"
            (input)="query.set($any($event.target).value)"
          />
        </mat-form-field>
        <div class="filter-grid">
          <mat-form-field appearance="outline">
            <mat-label>Contributor</mat-label>
            <mat-select
              aria-label="Filter by contributor"
              [value]="contributorFilter()"
              (selectionChange)="contributorFilter.set($event.value)"
            >
              <mat-option value="all">All contributors</mat-option>
              @for (option of contributorOptions(); track option) {
                <mat-option [value]="option">{{ option }}</mat-option>
              }
            </mat-select>
          </mat-form-field>
          <mat-form-field appearance="outline">
            <mat-label>Month</mat-label>
            <mat-select
              aria-label="Filter by month"
              [value]="dateFilter()"
              (selectionChange)="dateFilter.set($event.value)"
            >
              <mat-option value="all">All dates</mat-option>
              @for (option of dateOptions(); track option.key) {
                <mat-option [value]="option.key">{{ option.label }}</mat-option>
              }
            </mat-select>
          </mat-form-field>
          <mat-form-field appearance="outline">
            <mat-label>Milestone</mat-label>
            <mat-select
              aria-label="Filter by milestone"
              [value]="milestoneFilter()"
              (selectionChange)="milestoneFilter.set($event.value)"
            >
              <mat-option value="all">All milestones</mat-option>
              @for (option of milestoneOptions(); track option) {
                <mat-option [value]="option">{{ option }}</mat-option>
              }
            </mat-select>
          </mat-form-field>
          <mat-form-field appearance="outline">
            <mat-label>Memory type</mat-label>
            <mat-select
              aria-label="Filter by memory type"
              [value]="typeFilter()"
              (selectionChange)="typeFilter.set($event.value)"
            >
              <mat-option value="all">All types</mat-option>
              <mat-option value="text">Text</mat-option>
              <mat-option value="voice">Voice</mat-option>
              <mat-option value="photo">Photo</mat-option>
            </mat-select>
          </mat-form-field>
        </div>
        @if (hasActiveFilters()) {
          <div class="filter-summary">
            <p role="status">
              {{ resultCount() }} of {{ totalCount() }}
              {{ totalCount() === 1 ? 'memory' : 'memories' }} match your filters.
            </p>
            <button mat-stroked-button type="button" (click)="clearFilters()">Clear filters</button>
          </div>
        } @else if (totalCount() > 0) {
          <p class="filter-summary" role="status">
            Showing {{ totalCount() }}
            {{ totalCount() === 1 ? 'memory' : 'memories' }}
          </p>
        }
      </section>

      @if (loading()) {
        <mw-loading-state title="Loading timeline…" />
      } @else if (error()) {
        <mw-error-state
          title="Timeline unavailable"
          [description]="error() ?? ''"
          [retryable]="true"
          (retry)="loadMemories()"
        />
      } @else if (filteredMemories().length === 0) {
        @if (hasActiveFilters()) {
          <mw-empty-state
            title="No memories match your filters"
            description="Try changing or clearing your filters to revisit more of this chronicle."
          >
            <button mat-stroked-button type="button" (click)="clearFilters()">Clear filters</button>
          </mw-empty-state>
        } @else {
          <mw-empty-state
            title="No memories found"
            description="Capture a text, photo, or voice memory to begin this chronicle."
          >
            @if (canContribute(auth.currentRole())) {
              <a mat-flat-button color="primary" routerLink="/capture">Capture a memory</a>
            }
          </mw-empty-state>
        }
      } @else {
        <div class="timeline-groups">
          @for (group of groupedMemories(); track group.key) {
            <section class="month-group" [attr.aria-labelledby]="'month-' + group.key">
              <div class="month-heading">
                <h2 [id]="'month-' + group.key">{{ group.label }}</h2>
                <span class="month-count">
                  {{ group.memories.length }}
                  {{ group.memories.length === 1 ? 'memory' : 'memories' }}
                </span>
              </div>
              <div class="timeline-list">
                @for (memory of group.memories; track memory.id) {
                  <mw-memory-card
                    [memory]="memory"
                    [canTogglePrivacy]="canManagePrivacy()"
                    (togglePrivacy)="toggleMemoryPrivacy($event)"
                  />
                }
              </div>
            </section>
          }
        </div>
      }
    }
  `,
  styles: [
    `
      .timeline-filters {
        margin-bottom: var(--mw-space-5);
      }
      .search-field {
        width: 100%;
        max-width: 420px;
        margin-bottom: var(--mw-space-2);
      }
      .filter-grid {
        display: grid;
        grid-template-columns: repeat(auto-fit, minmax(min(11rem, 100%), 1fr));
        gap: var(--mw-space-3);
      }
      .filter-summary {
        display: flex;
        flex-wrap: wrap;
        align-items: center;
        gap: var(--mw-space-3);
        margin: var(--mw-space-2) 0 0;
        color: var(--mw-text-muted);
        font-size: var(--mw-font-size-sm);
      }
      .filter-summary p {
        margin: 0;
      }
      .timeline-groups {
        display: flex;
        flex-direction: column;
        gap: var(--mw-space-6);
      }
      .month-group {
        min-width: 0;
      }
      .month-heading {
        display: flex;
        flex-wrap: wrap;
        align-items: baseline;
        justify-content: space-between;
        gap: var(--mw-space-2);
        margin-bottom: var(--mw-space-3);
        padding-bottom: var(--mw-space-2);
        border-bottom: 1px solid var(--mw-border);
      }
      .month-heading h2 {
        margin: 0;
        font-family: var(--mw-font-display);
        font-size: var(--mw-font-size-xl);
      }
      .month-count {
        color: var(--mw-text-muted);
        font-size: var(--mw-font-size-sm);
      }
      .timeline-list {
        display: flex;
        flex-direction: column;
        gap: var(--mw-space-4);
      }
      @media (max-width: 640px) {
        .filter-grid {
          grid-template-columns: 1fr;
        }
      }
    `,
  ],
})
export class TimelineComponent implements OnInit {
  readonly session = inject(SessionContextService);
  readonly auth = inject(AuthService);
  readonly memories = signal<Memory[]>([]);
  readonly query = signal('');
  readonly contributorFilter = signal('all');
  readonly dateFilter = signal('all');
  readonly milestoneFilter = signal('all');
  readonly typeFilter = signal<MemoryTypeFilter>('all');
  readonly loading = signal(false);
  readonly error = signal<string | null>(null);
  readonly feedback = signal<string | null>(null);
  readonly actionError = signal<string | null>(null);
  readonly canManagePrivacy = this.auth.isOwner;
  readonly canContribute = canContribute;

  readonly hasChronicle = computed(() => this.session.activeChronicleId() !== null);
  readonly title = computed(() => {
    const name = this.session.activeChronicle()?.name;
    return name ? `${name}'s Story` : 'Family Timeline';
  });
  readonly subtitle = computed(() => {
    const name = this.session.activeChronicle()?.name;
    return name
      ? `Memories for ${name}, gathered in order from your family.`
      : 'Choose a chronicle to revisit family memories.';
  });

  private readonly visibleMemories = computed(() => {
    const contributorId =
      this.auth.activeMembership()?.contributorId ?? this.auth.principal()?.userId;
    return filterVisibleMemories(this.memories(), this.auth.currentRole(), contributorId);
  });
  readonly totalCount = computed(() => this.visibleMemories().length);
  readonly contributorOptions = computed(() =>
    [
      ...new Set(
        this.visibleMemories()
          .map((memory) => memory.authorAlias)
          .filter(Boolean),
      ),
    ].sort((left, right) => left.localeCompare(right)),
  );
  readonly dateOptions = computed(() => {
    const keys = [
      ...new Set(
        this.visibleMemories()
          .map(monthKeyFor)
          .filter((key) => key !== 'undated'),
      ),
    ].sort((left, right) => right.localeCompare(left));
    return keys.map((key) => ({ key, label: monthLabelFor(key) }));
  });
  readonly milestoneOptions = computed(() =>
    [
      ...new Set(
        this.visibleMemories()
          .map((memory) => memory.milestoneChapter?.trim() ?? '')
          .filter(Boolean),
      ),
    ].sort((left, right) => left.localeCompare(right)),
  );
  readonly hasActiveFilters = computed(
    () =>
      this.query().trim().length > 0 ||
      this.contributorFilter() !== 'all' ||
      this.dateFilter() !== 'all' ||
      this.milestoneFilter() !== 'all' ||
      this.typeFilter() !== 'all',
  );
  readonly filteredMemories = computed(() => {
    const query = this.query().trim().toLowerCase();
    const contributor = this.contributorFilter();
    const date = this.dateFilter();
    const milestone = this.milestoneFilter();
    const type = this.typeFilter();
    return this.visibleMemories()
      .filter((memory) => {
        if (contributor !== 'all' && memory.authorAlias !== contributor) return false;
        if (date !== 'all' && monthKeyFor(memory) !== date) return false;
        if (milestone !== 'all' && memory.milestoneChapter !== milestone) return false;
        if (!memoryMatchesType(memory, type)) return false;
        if (!query) return true;
        const haystack = [
          memory.text,
          memory.authorAlias,
          memory.authorName,
          memory.authorRelation,
          memory.milestoneChapter ?? '',
          ...(memory.tags ?? []),
        ]
          .join(' ')
          .toLowerCase();
        return haystack.includes(query);
      })
      .sort((left, right) => (right.date ?? '').localeCompare(left.date ?? ''));
  });
  readonly resultCount = computed(() => this.filteredMemories().length);
  readonly groupedMemories = computed<TimelineGroup[]>(() => {
    const groups = new Map<string, Memory[]>();
    for (const memory of this.filteredMemories()) {
      const key = monthKeyFor(memory);
      const list = groups.get(key) ?? [];
      list.push(memory);
      groups.set(key, list);
    }
    return [...groups.entries()].map(([key, memories]) => ({
      key,
      label: monthLabelFor(key),
      memories,
    }));
  });

  private loadedChronicleId: string | null | undefined = null;
  private loadRequestId = 0;

  constructor() {
    effect(() => {
      const chronicleId = this.session.activeChronicleId();
      if (chronicleId === this.loadedChronicleId) return;
      this.loadedChronicleId = chronicleId;
      untracked(() => {
        this.clearFilters();
        this.memories.set([]);
        this.error.set(null);
        this.feedback.set(null);
        this.actionError.set(null);
        if (chronicleId) {
          void this.loadMemories();
        }
      });
    });
  }

  async ngOnInit(): Promise<void> {
    const chronicleId = this.session.activeChronicleId();
    this.loadedChronicleId = chronicleId;
    if (chronicleId) {
      await this.loadMemories();
    }
  }

  clearFilters(): void {
    this.query.set('');
    this.contributorFilter.set('all');
    this.dateFilter.set('all');
    this.milestoneFilter.set('all');
    this.typeFilter.set('all');
  }

  async toggleMemoryPrivacy(memory: Memory): Promise<void> {
    if (!this.auth.isOwner()) return;
    this.actionError.set(null);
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
      this.actionError.set(
        toUserFacingMessage(err, 'We could not update this memory. Please try again.'),
      );
    }
  }

  async loadMemories(): Promise<void> {
    const chronicleId = this.session.activeChronicleId();
    if (!chronicleId) {
      this.memories.set([]);
      return;
    }
    const requestId = ++this.loadRequestId;
    this.loading.set(true);
    this.error.set(null);
    this.actionError.set(null);
    try {
      const memories = await defaultBffClient.listMemories(chronicleId);
      if (requestId !== this.loadRequestId || chronicleId !== this.session.activeChronicleId()) {
        return;
      }
      this.memories.set(memories);
    } catch (err) {
      if (requestId !== this.loadRequestId) return;
      this.error.set(toUserFacingMessage(err, 'We could not load the timeline. Please try again.'));
    } finally {
      if (requestId === this.loadRequestId) {
        this.loading.set(false);
      }
    }
  }
}
