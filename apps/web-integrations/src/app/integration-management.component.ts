import {
  ChangeDetectionStrategy,
  Component,
  OnInit,
  computed,
  inject,
  signal,
} from '@angular/core';
import { FormsModule } from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { MatCardModule } from '@angular/material/card';
import { MatCheckboxModule } from '@angular/material/checkbox';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatInputModule } from '@angular/material/input';
import { MatSelectModule } from '@angular/material/select';
import {
  defaultBffClient,
  resolveApiBaseUrl,
  toUserFacingMessage,
  type IntegrationGrant,
} from '@memorywell/ts-lib-api-client';
import type { ChildChronicle } from '@memorywell/ts-lib-domain';
import { AuthService, SessionContextService } from '@memorywell/web-lib-auth';
import {
  EmptyStateComponent,
  ErrorStateComponent,
  LoadingStateComponent,
  PageHeaderComponent,
  StatusBannerComponent,
} from '@memorywell/web-lib-ui';

const SCOPE_LABELS: Record<string, string> = {
  'memory.read': 'Read memories and chronicles',
  'memory.write': 'Create and update memories',
  'media.read': 'Read attached photos and audio',
  'media.write': 'Attach photos and audio',
  'transcript.write': 'Submit authorized transcripts',
};

@Component({
  selector: 'mw-integrations',
  standalone: true,
  imports: [
    FormsModule,
    MatButtonModule,
    MatCardModule,
    MatCheckboxModule,
    MatFormFieldModule,
    MatInputModule,
    MatSelectModule,
    EmptyStateComponent,
    ErrorStateComponent,
    LoadingStateComponent,
    PageHeaderComponent,
    StatusBannerComponent,
  ],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <mw-page-header
      title="Connect your AI"
      subtitle="Grant your own compatible AI client least-privilege, revocable access to selected chronicles."
    />

    <mw-status-banner [message]="statusMessage()" [tone]="statusTone()" />

    <mat-card appearance="outlined" class="integration-card">
      <mat-card-content>
        <h2>How it works</h2>
        <p>
          MemoryWell does not run AI for you. Sign in with your own AI client through the MCP or
          contributor API using a delegated token, choose the chronicle and scopes below, and revoke
          access at any time. Tokens stay in your client and are never shown here.
        </p>
        <p class="mcp-hint">
          MCP endpoint: <code>{{ apiBaseUrl }}/api/mcp</code> · Skill:
          <code>skills/memorywell-contributor/SKILL.md</code>
        </p>
      </mat-card-content>
    </mat-card>

    <mat-card appearance="outlined" class="integration-card">
      <mat-card-content>
        <h2>Create a connection grant</h2>
        @if (loading()) {
          <mw-loading-state title="Loading chronicles and grants…" />
        } @else if (loadError()) {
          <mw-error-state
            title="Connections unavailable"
            [description]="loadError() ?? ''"
            [retryable]="true"
            (retry)="load()"
          />
        } @else if (chronicles().length === 0) {
          <mw-empty-state
            title="No chronicle available"
            description="A household owner needs to create a chronicle before you can grant AI access."
          />
        } @else {
          <form (ngSubmit)="createGrant()" class="grant-form">
            <mat-form-field appearance="outline">
              <mat-label>Chronicle</mat-label>
              <mat-select name="chronicleId" [(ngModel)]="chronicleId" required>
                @for (chronicle of chronicles(); track chronicle.id) {
                  <mat-option [value]="chronicle.id">{{ chronicle.name }}</mat-option>
                }
              </mat-select>
            </mat-form-field>
            @if (availableClients().length > 0) {
              <mat-form-field appearance="outline">
                <mat-label>Verified integration client</mat-label>
                <mat-select name="clientId" [(ngModel)]="clientId" required>
                  @for (client of availableClients(); track client) {
                    <mat-option [value]="client">{{ client }}</mat-option>
                  }
                </mat-select>
                <mat-hint
                  >Grants are bound to the verified OAuth client identifier, not a display
                  name.</mat-hint
                >
              </mat-form-field>
            } @else {
              <p class="mcp-hint">
                No additional integration client is configured. Consent will bind to this verified
                browser session client.
              </p>
            }
            <fieldset class="scope-list" aria-label="Allowed scopes">
              <legend>Allowed scopes</legend>
              @for (scope of availableScopes(); track scope) {
                <mat-checkbox
                  [checked]="isSelected(scope)"
                  (change)="toggleScope(scope, $event.checked)"
                >
                  {{ scopeLabel(scope) }} (<code>{{ scope }}</code
                  >)
                </mat-checkbox>
              }
            </fieldset>
            <button
              mat-flat-button
              color="primary"
              type="submit"
              [disabled]="saving() || !chronicleId || selectedScopes().size === 0"
            >
              {{ saving() ? 'Connecting…' : 'Connect AI' }}
            </button>
          </form>
        }
      </mat-card-content>
    </mat-card>

    <section class="grants-section" aria-labelledby="grants-heading">
      <h2 id="grants-heading">Connections</h2>
      @if (grants().length === 0) {
        <p class="empty-note">No AI connections yet. You can keep contributing manually anytime.</p>
      } @else {
        <ul class="grant-list">
          @for (grant of grants(); track grant.id) {
            <li class="grant-item">
              <div>
                <strong>{{ chronicleName(grant.chronicleId) }}</strong>
                <span class="grant-client">
                  Verified client: {{ grant.clientId || 'Unbound (re-consent required)' }}
                </span>
                <p class="grant-scopes">{{ scopesText(grant.scopes) }}</p>
                <p class="grant-scopes">{{ grantStateText(grant) }}</p>
              </div>
              <button
                mat-stroked-button
                type="button"
                [disabled]="saving() || !isGrantActive(grant)"
                [attr.aria-label]="'Revoke AI connection for ' + chronicleName(grant.chronicleId)"
                (click)="revokeGrant(grant)"
              >
                {{
                  isGrantActive(grant)
                    ? 'Revoke'
                    : grant.status === 'revoked'
                      ? 'Revoked'
                      : 'Expired'
                }}
              </button>
            </li>
          }
        </ul>
      }
    </section>
  `,
  styles: [
    `
      :host {
        display: block;
      }
      .integration-card,
      .grants-section {
        margin-top: var(--mw-space-5);
      }
      .grant-form {
        display: grid;
        gap: var(--mw-space-3);
        max-width: 40rem;
      }
      .scope-list {
        display: grid;
        gap: var(--mw-space-2);
        border: 1px solid var(--mw-border);
        border-radius: var(--mw-radius-md);
        padding: var(--mw-space-3);
      }
      .scope-list legend {
        padding: 0 var(--mw-space-1);
        font-weight: var(--mw-font-weight-semibold);
      }
      .grant-list {
        display: grid;
        gap: var(--mw-space-3);
        list-style: none;
        margin: 0;
        padding: 0;
      }
      .grant-item {
        display: flex;
        flex-wrap: wrap;
        align-items: center;
        justify-content: space-between;
        gap: var(--mw-space-3);
        border: 1px solid var(--mw-border);
        border-radius: var(--mw-radius-md);
        padding: var(--mw-space-3);
      }
      .grant-client,
      .grant-scopes,
      .mcp-hint,
      .empty-note {
        color: var(--mw-text-muted);
        font-size: var(--mw-font-size-sm);
        overflow-wrap: anywhere;
      }
      .grant-client {
        display: block;
      }
      .grant-scopes {
        margin: var(--mw-space-1) 0 0;
      }
    `,
  ],
})
export class IntegrationManagementComponent implements OnInit {
  private readonly auth = inject(AuthService);
  private readonly session = inject(SessionContextService);

  readonly apiBaseUrl = resolveApiBaseUrl();
  readonly grants = signal<IntegrationGrant[]>([]);
  readonly chronicles = signal<ChildChronicle[]>([]);
  readonly availableScopes = signal<string[]>([]);
  readonly availableClients = signal<string[]>([]);
  readonly selectedScopes = signal<Set<string>>(new Set());
  readonly loading = signal(true);
  readonly saving = signal(false);
  readonly loadError = signal<string | null>(null);
  readonly statusMessage = signal<string | null>(null);
  readonly statusTone = signal<'info' | 'success' | 'error'>('info');
  readonly activeGrants = computed(() =>
    this.grants().filter((grant) => this.isGrantActive(grant)),
  );
  chronicleId = '';
  clientId = '';

  async ngOnInit(): Promise<void> {
    await this.load();
  }

  async load(): Promise<void> {
    this.loading.set(true);
    this.loadError.set(null);
    try {
      let householdId = this.session.activeHouseholdId();
      if (!householdId) {
        const households = await defaultBffClient.listHouseholds();
        householdId = households[0]?.id ?? null;
        if (householdId) this.session.selectHousehold(householdId);
      }
      const [grantList, chronicles] = await Promise.all([
        defaultBffClient.listIntegrationGrants(true),
        householdId
          ? defaultBffClient.listChronicles(householdId)
          : Promise.resolve(this.session.chronicles()),
      ]);
      this.grants.set(grantList.grants);
      this.availableScopes.set(grantList.availableScopes);
      this.availableClients.set(grantList.availableClients ?? []);
      if (!this.clientId && this.availableClients().length > 0) {
        this.clientId = this.availableClients()[0];
      }
      this.chronicles.set(chronicles);
      if (!this.chronicleId && chronicles.length > 0) {
        this.chronicleId = this.session.activeChronicleId() ?? chronicles[0].id;
      }
      const validIds = new Set(chronicles.map((item) => item.id));
      if (this.chronicleId && !validIds.has(this.chronicleId)) {
        this.chronicleId = chronicles[0]?.id ?? '';
      }
    } catch (err) {
      this.loadError.set(
        toUserFacingMessage(err, 'We could not load your AI connections. Please try again.'),
      );
    } finally {
      this.loading.set(false);
    }
  }

  isSelected(scope: string): boolean {
    return this.selectedScopes().has(scope);
  }

  toggleScope(scope: string, checked: boolean): void {
    const next = new Set(this.selectedScopes());
    if (checked) next.add(scope);
    else next.delete(scope);
    this.selectedScopes.set(next);
  }

  async createGrant(): Promise<void> {
    if (this.saving()) return;
    const scopes = [...this.selectedScopes()];
    if (!this.chronicleId || scopes.length === 0) return;
    this.saving.set(true);
    this.statusMessage.set(null);
    try {
      await defaultBffClient.createIntegrationGrant({
        chronicleId: this.chronicleId,
        scopes,
        ...(this.clientId.trim() ? { clientId: this.clientId.trim() } : {}),
      });
      this.selectedScopes.set(new Set());
      this.statusTone.set('success');
      this.statusMessage.set('AI connection granted. You can revoke it at any time.');
      await this.load();
    } catch (err) {
      this.statusTone.set('error');
      this.statusMessage.set(
        toUserFacingMessage(err, 'We could not create this AI connection. Please try again.'),
      );
    } finally {
      this.saving.set(false);
    }
  }

  async revokeGrant(grant: IntegrationGrant): Promise<void> {
    if (this.saving()) return;
    this.saving.set(true);
    this.statusMessage.set(null);
    try {
      await defaultBffClient.revokeIntegrationGrant(grant.id);
      this.statusTone.set('success');
      this.statusMessage.set('AI connection revoked. Future requests will be denied.');
      await this.load();
    } catch (err) {
      this.statusTone.set('error');
      this.statusMessage.set(
        toUserFacingMessage(err, 'We could not revoke this AI connection. Please try again.'),
      );
    } finally {
      this.saving.set(false);
    }
  }

  chronicleName(chronicleId: string): string {
    return this.chronicles().find((item) => item.id === chronicleId)?.name ?? chronicleId;
  }

  scopeLabel(scope: string): string {
    return SCOPE_LABELS[scope] ?? scope;
  }

  scopesText(scopes: string[]): string {
    return scopes.map((scope) => this.scopeLabel(scope)).join(' · ');
  }

  isGrantActive(grant: IntegrationGrant): boolean {
    if (grant.status !== 'active') return false;
    if (!grant.expiresAt) return true;
    const expires = Date.parse(grant.expiresAt);
    return Number.isFinite(expires) && expires > Date.now();
  }

  grantStateText(grant: IntegrationGrant): string {
    if (grant.status === 'revoked') {
      return grant.revokedAt ? `Revoked at ${grant.revokedAt}` : 'Revoked';
    }
    if (!grant.expiresAt) return 'Active · no expiry';
    const expires = Date.parse(grant.expiresAt);
    if (!Number.isFinite(expires) || expires <= Date.now()) return 'Expired';
    return `Active · expires ${grant.expiresAt}`;
  }
}
