import {
  ChangeDetectionStrategy,
  Component,
  OnInit,
  computed,
  inject,
  signal,
} from '@angular/core';
import { MatButtonModule } from '@angular/material/button';
import { MatDialog } from '@angular/material/dialog';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatSelectModule } from '@angular/material/select';
import { RouterLink } from '@angular/router';
import { defaultBffClient, toUserFacingMessage } from '@memorywell/ts-lib-api-client';
import type { Memory } from '@memorywell/ts-lib-domain';
import { AuthService, SessionContextService } from '@memorywell/web-lib-auth';
import {
  EmptyStateComponent,
  PageHeaderComponent,
  StatusBannerComponent,
} from '@memorywell/web-lib-ui';
import { firstValueFrom } from 'rxjs';
import { ChronicleCardComponent } from './chronicle-card.component';
import { CreateEntityDialogComponent, CreateEntityDialogData } from './dashboard-create.dialog';
import { RecentActivityFeedComponent } from './recent-activity-feed.component';

const RECENT_PAGE_SIZE = 5;

@Component({
  selector: 'mw-dashboard',
  standalone: true,
  imports: [
    RouterLink,
    MatButtonModule,
    MatFormFieldModule,
    MatSelectModule,
    PageHeaderComponent,
    StatusBannerComponent,
    EmptyStateComponent,
    ChronicleCardComponent,
    RecentActivityFeedComponent,
  ],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <mw-page-header
      title="Household & Chronicles"
      [subtitle]="session.activeHousehold()?.name ?? 'Select a household to explore.'"
    >
      @if (session.households().length > 1) {
        <mat-form-field appearance="outline" class="household-field">
          <mat-label>Household</mat-label>
          <mat-select
            [value]="session.activeHouseholdId()"
            (selectionChange)="onHouseholdChange($event.value)"
          >
            @for (h of session.households(); track h.id) {
              <mat-option [value]="h.id">{{ h.name }}</mat-option>
            }
          </mat-select>
        </mat-form-field>
      }
      @if (isOwner() && pendingReviews() > 0) {
        <a mat-stroked-button color="primary" routerLink="/review">
          Pending reviews ({{ pendingReviews() }})
        </a>
      }
      <button mat-stroked-button type="button" [disabled]="busy()" (click)="createHousehold()">
        New household
      </button>
      @if (session.activeHouseholdId()) {
        <button mat-stroked-button type="button" [disabled]="busy()" (click)="createChronicle()">
          New chronicle
        </button>
      }
      <a mat-flat-button color="primary" routerLink="/capture">Capture Memory</a>
    </mw-page-header>

    <mw-status-banner [message]="error()" tone="error" />
    <mw-status-banner [message]="notice()" tone="success" />

    @if (loading()) {
      <p>Loading…</p>
    } @else if (session.households().length === 0) {
      <mw-empty-state
        title="No households yet"
        description="Create a household to start your first family chronicle."
      >
        <button
          mat-flat-button
          color="primary"
          type="button"
          [disabled]="busy()"
          (click)="createHousehold()"
        >
          Create household
        </button>
        <a mat-stroked-button routerLink="/admin">Open Admin</a>
      </mw-empty-state>
    } @else {
      <div class="overview-layout">
        <section class="chronicles-section">
          @if (session.chronicles().length === 0) {
            <mw-empty-state
              title="No chronicles yet"
              description="Create a chronicle for this household to start capturing memories."
            >
              <button
                mat-flat-button
                color="primary"
                type="button"
                [disabled]="busy()"
                (click)="createChronicle()"
              >
                Create chronicle
              </button>
              <a mat-stroked-button routerLink="/admin">Open Admin</a>
            </mw-empty-state>
          } @else {
            <div class="chronicle-grid">
              @for (chronicle of session.chronicles(); track chronicle.id) {
                <mw-chronicle-card
                  [chronicle]="chronicle"
                  (selectChronicle)="session.selectChronicle($event)"
                />
              }
            </div>
          }
        </section>

        <mw-recent-activity-feed
          [memories]="recentMemories()"
          [loading]="loadingActivity()"
          [hasMore]="hasMore()"
          (showMore)="showMore()"
        />
      </div>
    }
  `,
  styles: [
    `
      .household-field {
        min-width: 200px;
      }
      .overview-layout {
        display: grid;
        grid-template-columns: 1fr;
        gap: 1.5rem;
      }
      @media (min-width: 960px) {
        .overview-layout {
          grid-template-columns: 2fr 1fr;
        }
      }
      .chronicle-grid {
        display: grid;
        grid-template-columns: repeat(auto-fill, minmax(280px, 1fr));
        gap: 1rem;
      }
    `,
  ],
})
export class DashboardComponent implements OnInit {
  readonly session = inject(SessionContextService);
  readonly auth = inject(AuthService);
  private readonly dialog = inject(MatDialog);
  readonly loading = signal(false);
  readonly busy = signal(false);
  readonly error = signal<string | null>(null);
  readonly notice = signal<string | null>(null);
  readonly pendingReviews = signal(0);
  readonly allMemories = signal<Memory[]>([]);
  readonly visibleCount = signal(RECENT_PAGE_SIZE);
  readonly loadingActivity = signal(false);

  private activeLoadId = 0;

  readonly isOwner = computed(() => this.auth.currentRole() === 'Owner');

  readonly recentMemories = computed(() => {
    const sorted = [...this.allMemories()].sort((a, b) =>
      (b.date ?? '').localeCompare(a.date ?? ''),
    );
    return sorted.slice(0, this.visibleCount());
  });

  readonly hasMore = computed(() => this.visibleCount() < this.allMemories().length);

  async ngOnInit(): Promise<void> {
    this.loading.set(true);
    this.error.set(null);
    try {
      const households = await defaultBffClient.listHouseholds();
      this.session.setHouseholds(households);
      const householdId = this.session.activeHouseholdId();
      if (householdId) {
        await this.loadHousehold(householdId);
      }
    } catch (err) {
      this.error.set(
        toUserFacingMessage(err, 'We could not load your dashboard. Please try again.'),
      );
    } finally {
      this.loading.set(false);
    }
  }

  async onHouseholdChange(householdId: string): Promise<void> {
    this.session.selectHousehold(householdId);
    await this.loadHousehold(householdId);
  }

  async createHousehold(): Promise<void> {
    if (this.busy()) return;
    const name = await this.promptForName({
      title: 'New household',
      fieldLabel: 'Household name',
      submitLabel: 'Create household',
    });
    if (!name) return;
    this.busy.set(true);
    this.error.set(null);
    this.notice.set(null);
    try {
      const created = await defaultBffClient.createHousehold(name);
      const households = await defaultBffClient.listHouseholds();
      this.session.setHouseholds(households);
      this.session.selectHousehold(created.id);
      this.session.selectChronicle(null);
      await this.loadHousehold(created.id);
      this.session.selectHousehold(created.id);
      if (!this.error()) {
        this.notice.set(`Created household "${created.name}".`);
      }
    } catch (err) {
      this.error.set(
        toUserFacingMessage(err, 'We could not create the household. Please try again.'),
      );
    } finally {
      this.busy.set(false);
    }
  }

  async createChronicle(): Promise<void> {
    if (this.busy()) return;
    const householdId = this.session.activeHouseholdId();
    if (!householdId) {
      this.error.set('Select or create a household before adding a chronicle.');
      return;
    }
    const household = this.session.activeHousehold();
    const name = await this.promptForName({
      title: household ? `New chronicle for ${household.name}` : 'New chronicle',
      fieldLabel: 'Chronicle name',
      submitLabel: 'Create chronicle',
    });
    if (!name) return;
    this.busy.set(true);
    this.error.set(null);
    this.notice.set(null);
    try {
      const created = await defaultBffClient.createChronicle(householdId, name);
      const chronicles = await defaultBffClient.listChronicles(householdId);
      this.session.setChronicles(chronicles);
      this.session.selectChronicle(created.id);
      this.notice.set(`Created chronicle "${created.name}".`);
    } catch (err) {
      this.error.set(
        toUserFacingMessage(err, 'We could not create the chronicle. Please try again.'),
      );
    } finally {
      this.busy.set(false);
    }
  }

  async loadHousehold(householdId: string): Promise<void> {
    const loadId = ++this.activeLoadId;
    this.loading.set(true);
    this.error.set(null);
    this.notice.set(null);
    this.allMemories.set([]);
    this.visibleCount.set(RECENT_PAGE_SIZE);
    try {
      const chronicles = await defaultBffClient.listChronicles(householdId);
      if (loadId !== this.activeLoadId) return;
      this.session.setChronicles(chronicles);

      if (this.isOwner()) {
        const flags = await defaultBffClient.listFlags(householdId);
        if (loadId !== this.activeLoadId) return;
        this.pendingReviews.set(flags.filter((f) => f.status === 'pending').length);
      } else {
        this.pendingReviews.set(0);
      }

      this.loadingActivity.set(true);
      const memArrays = await Promise.all(
        chronicles.map((c) => defaultBffClient.listMemories(c.id).catch(() => [] as Memory[])),
      );
      if (loadId !== this.activeLoadId) return;
      this.allMemories.set(memArrays.flat());
    } catch (err) {
      if (loadId !== this.activeLoadId) return;
      this.error.set(
        toUserFacingMessage(err, 'We could not load this household. Please try again.'),
      );
    } finally {
      if (loadId === this.activeLoadId) {
        this.loading.set(false);
        this.loadingActivity.set(false);
      }
    }
  }

  showMore(): void {
    this.visibleCount.set(this.visibleCount() + RECENT_PAGE_SIZE);
  }

  private async promptForName(data: CreateEntityDialogData): Promise<string | null> {
    const ref = this.dialog.open<
      CreateEntityDialogComponent,
      CreateEntityDialogData,
      string | null
    >(CreateEntityDialogComponent, { data, autoFocus: 'first-tabbable' });
    return (await firstValueFrom(ref.afterClosed())) ?? null;
  }
}
