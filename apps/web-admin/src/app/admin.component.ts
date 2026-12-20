import { ChangeDetectionStrategy, Component, OnInit, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { MatCardModule } from '@angular/material/card';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatInputModule } from '@angular/material/input';
import { defaultBffClient, toUserFacingMessage } from '@memorywell/ts-lib-api-client';
import type { Contributor } from '@memorywell/ts-lib-domain';
import { SessionContextService } from '@memorywell/web-lib-auth';
import { PageHeaderComponent, StatusBannerComponent } from '@memorywell/web-lib-ui';

@Component({
  selector: 'mw-admin',
  standalone: true,
  imports: [
    FormsModule,
    MatButtonModule,
    MatCardModule,
    MatFormFieldModule,
    MatInputModule,
    PageHeaderComponent,
    StatusBannerComponent,
  ],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <mw-page-header
      title="Circle & Administration"
      subtitle="Manage household chronicles, contributors, and roles."
    />

    <mw-status-banner [message]="statusMessage()" [tone]="statusTone()" />

    <div class="admin-grid">
      <mat-card appearance="outlined" class="admin-card">
        <mat-card-header>
          <mat-card-title>Create Chronicle</mat-card-title>
        </mat-card-header>
        <mat-card-content>
          <form (ngSubmit)="createChronicle()" class="admin-form">
            <mat-form-field appearance="outline">
              <mat-label>Child's Name</mat-label>
              <input matInput name="chronicleName" [(ngModel)]="chronicleName" required />
            </mat-form-field>
            <button mat-flat-button color="primary" type="submit">Add Chronicle</button>
          </form>
        </mat-card-content>
      </mat-card>

      <mat-card appearance="outlined" class="admin-card">
        <mat-card-header>
          <mat-card-title>Circle Members ({{ contributors().length }})</mat-card-title>
        </mat-card-header>
        <mat-card-content>
          @if (contributors().length === 0) {
            <p class="muted">No contributors loaded for the active household.</p>
          } @else {
            <ul class="member-list">
              @for (c of contributors(); track c.id) {
                <li>
                  <strong>{{ c.displayAlias }}</strong> ({{ c.canonicalRelation }}) — {{ c.role }}
                </li>
              }
            </ul>
          }
        </mat-card-content>
      </mat-card>
    </div>
  `,
  styles: [
    `
      .admin-grid {
        display: grid;
        grid-template-columns: repeat(auto-fit, minmax(300px, 1fr));
        gap: 1.5rem;
      }
      .admin-card {
        border-radius: var(--mw-radius-card);
      }
      .admin-form {
        display: flex;
        flex-direction: column;
        gap: 0.75rem;
        margin-top: 0.75rem;
      }
      .member-list {
        padding-left: 1.25rem;
        margin: 0.5rem 0 0;
      }
      .muted {
        color: var(--mw-text-muted);
      }
    `,
  ],
})
export class AdminComponent implements OnInit {
  private readonly session = inject(SessionContextService);
  readonly contributors = signal<Contributor[]>([]);
  readonly statusMessage = signal<string | null>(null);
  readonly statusTone = signal<'info' | 'success' | 'error'>('info');
  chronicleName = '';

  async ngOnInit(): Promise<void> {
    const householdId = this.session.activeHouseholdId();
    if (!householdId) return;
    try {
      this.contributors.set(await defaultBffClient.listContributors(householdId));
    } catch (err) {
      this.statusTone.set('error');
      this.statusMessage.set(
        toUserFacingMessage(
          err,
          'We could not load contributors for this household. Please try again.',
        ),
      );
    }
  }

  async createChronicle(): Promise<void> {
    const name = this.chronicleName.trim();
    const householdId = this.session.activeHouseholdId();
    if (!name || !householdId) {
      this.statusTone.set('error');
      this.statusMessage.set('Select a household and enter a chronicle name.');
      return;
    }

    try {
      const created = await defaultBffClient.createChronicle(householdId, name);
      this.session.setChronicles([...this.session.chronicles(), created]);
      this.chronicleName = '';
      this.statusTone.set('success');
      this.statusMessage.set(`Created chronicle "${created.name}".`);
    } catch (err) {
      this.statusTone.set('error');
      this.statusMessage.set(
        toUserFacingMessage(err, 'We could not create the chronicle. Please try again.'),
      );
    }
  }
}
