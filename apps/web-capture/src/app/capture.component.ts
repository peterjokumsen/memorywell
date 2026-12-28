import { TextFieldModule } from '@angular/cdk/text-field';
import {
  ChangeDetectionStrategy,
  Component,
  ElementRef,
  OnInit,
  computed,
  effect,
  inject,
  signal,
  untracked,
  viewChild,
} from '@angular/core';
import { FormsModule, NgForm } from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { MatCardModule } from '@angular/material/card';
import { MatCheckboxModule } from '@angular/material/checkbox';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatInputModule } from '@angular/material/input';
import { MatSelectModule } from '@angular/material/select';
import { RouterLink } from '@angular/router';
import { defaultBffClient, toUserFacingMessage } from '@memorywell/ts-lib-api-client';
import {
  CADENCE_OPTIONS,
  cadenceForChronicle,
  clearMemoryDraft,
  isValidAlias,
  loadMemoryDraft,
  memoryDraftKey,
  parseMemoryTags,
  resolveDisplayAlias,
  saveMemoryDraft,
  withAlias,
  withCadence,
  type Cadence,
  type Contributor,
  type MemoryDraft,
  type MemoryDraftScope,
} from '@memorywell/ts-lib-domain';
import { AuthService, MemorySaveService, SessionContextService } from '@memorywell/web-lib-auth';
import {
  EmptyStateComponent,
  PageHeaderComponent,
  StatusBannerComponent,
} from '@memorywell/web-lib-ui';

@Component({
  selector: 'mw-capture',
  standalone: true,
  imports: [
    FormsModule,
    TextFieldModule,
    MatButtonModule,
    MatCardModule,
    MatCheckboxModule,
    MatFormFieldModule,
    MatInputModule,
    MatSelectModule,
    RouterLink,
    EmptyStateComponent,
    PageHeaderComponent,
    StatusBannerComponent,
  ],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <mw-page-header title="Capture a Memory" [subtitle]="subtitle()" />

    @if (!hasChronicle()) {
      <mw-empty-state
        title="Choose a chronicle first"
        description="Open your family dashboard and select a child's chronicle before writing a memory."
      >
        <a mat-flat-button color="primary" routerLink="/dashboard">Back to dashboard</a>
      </mw-empty-state>
    } @else {
      <div class="capture-context" role="group" aria-label="Contribution context">
        <span class="context-chip">
          <span class="context-label">Chronicle</span>
          <strong>{{ chronicleName() }}</strong>
        </span>
        <span class="context-chip">
          <span class="context-label">Contributing as</span>
          <strong>{{ aliasLabel() }}</strong>
        </span>
      </div>

      <mw-status-banner [message]="statusMessage()" [tone]="statusTone()" />

      <div class="capture-layout">
        <mat-card appearance="outlined" class="editor-card">
          <mat-card-content>
            <aside class="inspiration" aria-label="Writing idea">
              <div>
                <p class="inspiration-eyebrow">Need a gentle start?</p>
                <p class="inspiration-text">{{ starterIdea }}</p>
              </div>
              <button mat-stroked-button type="button" (click)="useStarter()">
                Use this starting point
              </button>
            </aside>

            <form
              #memoryForm="ngForm"
              (ngSubmit)="saveMemory(memoryForm)"
              novalidate
              class="capture-form"
            >
              <mat-form-field appearance="outline" class="memory-field">
                <mat-label>Memory</mat-label>
                <textarea
                  #memoryText
                  matInput
                  name="text"
                  rows="6"
                  cdkTextareaAutosize
                  [cdkAutosizeMinRows]="6"
                  [cdkAutosizeMaxRows]="18"
                  [ngModel]="text"
                  (ngModelChange)="updateText($event)"
                  [attr.aria-describedby]="textError() ? 'memory-error' : 'memory-hint'"
                  [attr.aria-invalid]="textError() ? 'true' : null"
                  placeholder="Write the moment as you would tell it to a loved one…"
                ></textarea>
                @if (textError()) {
                  <mat-hint id="memory-hint" class="field-error" role="alert">
                    {{ textError() }}
                  </mat-hint>
                } @else {
                  <mat-hint id="memory-hint">
                    Saved as {{ aliasLabel() }} for {{ chronicleName() }}.
                  </mat-hint>
                }
              </mat-form-field>

              <details class="capture-details">
                <summary>Optional details</summary>
                <div class="details-body">
                  <mat-form-field appearance="outline">
                    <mat-label>Tags (optional)</mat-label>
                    <input
                      matInput
                      name="tags"
                      [ngModel]="tags"
                      (ngModelChange)="updateTags($event)"
                      placeholder="beach, family"
                      aria-describedby="tags-help"
                    />
                    <mat-hint id="tags-help">Separate tags with commas.</mat-hint>
                  </mat-form-field>
                  <mat-checkbox
                    name="isPrivate"
                    [ngModel]="isPrivate"
                    (ngModelChange)="updatePrivate($event)"
                  >
                    Keep this memory private
                  </mat-checkbox>
                  <p class="detail-hint">
                    Private memories follow your family's privacy rules and stay hidden from
                    Observers and other contributors.
                  </p>
                </div>
              </details>

              <details class="capture-details" open>
                <summary>Contributor preferences</summary>
                <div class="details-body">
                  <mat-form-field appearance="outline">
                    <mat-label>Display alias</mat-label>
                    <input
                      matInput
                      name="alias"
                      [ngModel]="alias"
                      (ngModelChange)="updateAlias($event)"
                      autocomplete="off"
                      [disabled]="loadingPreferences()"
                      [attr.aria-invalid]="aliasError() ? 'true' : null"
                      aria-describedby="alias-help"
                    />
                    <mat-hint id="alias-help">
                      This is how your name appears on memories, like Nana or Uncle Sam.
                    </mat-hint>
                  </mat-form-field>
                  @if (aliasError()) {
                    <p class="field-error" role="alert">{{ aliasError() }}</p>
                  }
                  <mat-form-field appearance="outline">
                    <mat-label>Prompt cadence</mat-label>
                    <mat-select
                      name="cadence"
                      [ngModel]="cadence"
                      [disabled]="loadingPreferences()"
                      (ngModelChange)="updateCadence($event)"
                    >
                      @for (option of cadenceOptions; track option.value) {
                        <mat-option [value]="option.value">
                          {{ option.label }} — {{ option.description }}
                        </mat-option>
                      }
                    </mat-select>
                    <mat-hint>
                      Kept with your contributor preferences for this household and chronicle.
                    </mat-hint>
                  </mat-form-field>
                  <div class="preference-actions">
                    <button
                      mat-stroked-button
                      type="button"
                      [disabled]="savingPreferences() || loadingPreferences()"
                      (click)="savePreferences()"
                    >
                      {{ savingPreferences() ? 'Saving preferences…' : 'Save preferences' }}
                    </button>
                    <span class="detail-hint">Applies to {{ chronicleName() }} only.</span>
                  </div>
                </div>
              </details>

              <details class="capture-details" open>
                <summary>Add a voice note or photo</summary>
                <div class="details-body media-inputs">
                  <div class="media-field">
                    <label for="capture-voice">Voice note (optional)</label>
                    <input
                      #voiceInput
                      id="capture-voice"
                      type="file"
                      accept="audio/*"
                      (change)="onVoiceSelected($event)"
                    />
                    @if (voiceFile(); as file) {
                      <p class="detail-hint">
                        Selected: {{ file.name }} ({{ formatBytes(file.size) }})
                      </p>
                    }
                  </div>
                  <div class="media-field">
                    <label for="capture-photo">Photo (optional)</label>
                    <input
                      #photoInput
                      id="capture-photo"
                      type="file"
                      accept="image/jpeg,image/png,image/webp"
                      (change)="onPhotoSelected($event)"
                    />
                    @if (photoFile(); as file) {
                      <p class="detail-hint">
                        Selected: {{ file.name }} ({{ formatBytes(file.size) }})
                      </p>
                    }
                  </div>
                  <p class="detail-hint">
                    Photos are resized for the timeline; voice notes are transcribed privately.
                  </p>
                </div>
              </details>

              <div class="capture-actions">
                <button mat-flat-button color="primary" type="submit" [disabled]="saving()">
                  {{ saving() ? 'Saving…' : 'Save Memory' }}
                </button>
                <p class="privacy-note">
                  Your memory is saved to {{ chronicleName() }}. Public by default — mark it private
                  above if you prefer.
                </p>
              </div>
            </form>
          </mat-card-content>
        </mat-card>
      </div>
    }
  `,
  styles: [
    `
      .capture-context {
        display: flex;
        flex-wrap: wrap;
        gap: var(--mw-space-2);
        margin-bottom: var(--mw-space-4);
      }
      .context-chip {
        display: inline-flex;
        flex-wrap: wrap;
        align-items: center;
        gap: var(--mw-space-2);
        min-width: 0;
        padding: var(--mw-space-2) var(--mw-space-3);
        border: 1px solid var(--mw-border);
        border-radius: var(--mw-radius-pill);
        background: var(--mw-surface-variant);
        overflow-wrap: anywhere;
      }
      .context-label {
        color: var(--mw-text-muted);
        font-size: var(--mw-font-size-sm);
      }
      .capture-layout {
        display: grid;
        gap: var(--mw-space-4);
        max-width: 760px;
        min-width: 0;
      }
      .editor-card {
        border: 1px solid var(--mw-border);
        border-radius: var(--mw-radius-card);
        background: var(--mw-surface);
        box-shadow: var(--mw-elevation-1);
      }
      .inspiration {
        display: flex;
        flex-wrap: wrap;
        align-items: center;
        justify-content: space-between;
        gap: var(--mw-space-3);
        margin-bottom: var(--mw-space-4);
        padding: var(--mw-space-3) var(--mw-space-4);
        border-left: 3px solid var(--mw-accent);
        border-radius: var(--mw-radius-sm);
        background: var(--mw-surface-variant);
      }
      .inspiration-eyebrow {
        margin: 0 0 var(--mw-space-1);
        color: var(--mw-primary);
        font-size: var(--mw-font-size-xs);
        font-weight: var(--mw-font-weight-semibold);
        letter-spacing: var(--mw-letter-spacing-wide);
        text-transform: uppercase;
      }
      .inspiration-text {
        margin: 0;
        color: var(--mw-text);
        line-height: var(--mw-line-height-normal);
      }
      .capture-form {
        display: flex;
        flex-direction: column;
        gap: var(--mw-space-3);
        min-width: 0;
      }
      .memory-field textarea {
        font-size: var(--mw-font-size-lg);
        line-height: var(--mw-line-height-relaxed);
      }
      .field-error {
        color: var(--mw-error);
        font-weight: var(--mw-font-weight-medium);
      }
      .capture-details {
        min-width: 0;
        max-width: 100%;
        padding: var(--mw-space-3);
        border: 1px solid var(--mw-border);
        border-radius: var(--mw-radius-md);
        background: var(--mw-bg);
        box-sizing: border-box;
      }
      .capture-details summary {
        min-height: 44px;
        display: flex;
        align-items: center;
        color: var(--mw-text);
        font-weight: var(--mw-font-weight-semibold);
        cursor: pointer;
      }
      .details-body {
        display: flex;
        flex-direction: column;
        gap: var(--mw-space-2);
        min-width: 0;
        margin-top: var(--mw-space-2);
      }
      .details-body mat-form-field {
        width: 100%;
      }
      .media-inputs {
        gap: var(--mw-space-3);
      }
      .media-field {
        display: flex;
        flex-direction: column;
        gap: var(--mw-space-1);
        min-width: 0;
      }
      .media-field label {
        color: var(--mw-text);
        font-weight: var(--mw-font-weight-medium);
      }
      .media-field input[type='file'] {
        width: 100%;
        max-width: 100%;
        min-width: 0;
        min-height: var(--mw-touch-target);
        box-sizing: border-box;
        color: var(--mw-text);
      }
      .detail-hint,
      .privacy-note {
        margin: 0;
        color: var(--mw-text-muted);
        font-size: var(--mw-font-size-sm);
        line-height: var(--mw-line-height-normal);
      }
      .preference-actions {
        display: flex;
        flex-wrap: wrap;
        align-items: center;
        gap: var(--mw-space-3);
      }
      .preference-actions button {
        min-height: var(--mw-touch-target);
      }
      .capture-actions {
        display: flex;
        flex-wrap: wrap;
        align-items: center;
        gap: var(--mw-space-3);
        margin-top: var(--mw-space-2);
      }
      .capture-actions button {
        min-height: var(--mw-touch-target);
      }
      @media (max-width: 640px) {
        .capture-layout {
          max-width: 100%;
        }
        .inspiration {
          padding: var(--mw-space-3);
        }
      }
    `,
  ],
})
export class CaptureComponent implements OnInit {
  private readonly auth = inject(AuthService);
  private readonly session = inject(SessionContextService);
  private readonly memorySave = inject(MemorySaveService);

  readonly cadenceOptions = CADENCE_OPTIONS;
  readonly starterIdea = 'A small moment from this week that made me smile was…';
  readonly chronicleId = computed(() => this.session.activeChronicleId());
  readonly chronicleName = computed(() => this.session.activeChronicle()?.name ?? 'your chronicle');
  readonly hasChronicle = computed(() => this.chronicleId() !== null);
  readonly subtitle = computed(() =>
    this.hasChronicle()
      ? `Tell the story for ${this.chronicleName()} in your own words.`
      : 'Choose a child’s chronicle from your dashboard to begin.',
  );

  private readonly memoryText = viewChild<ElementRef<HTMLTextAreaElement>>('memoryText');
  private readonly voiceInput = viewChild<ElementRef<HTMLInputElement>>('voiceInput');
  private readonly photoInput = viewChild<ElementRef<HTMLInputElement>>('photoInput');
  private readonly draftScope = computed<MemoryDraftScope | null>(() => {
    if (this.auth.state() !== 'ready') return null;
    const userId = this.auth.principal()?.userId;
    const membership = this.auth.activeMembership();
    const householdId = this.session.activeHouseholdId();
    const chronicleId = this.session.activeChronicleId();
    if (!userId || !membership || !householdId || !chronicleId) return null;
    return { userId, householdId, chronicleId };
  });
  private lastDraftKey: string | null = null;
  private lastDraftScope: MemoryDraftScope | null = null;
  private loadedPreferenceKey: string | null = null;
  private loadedContributor: Contributor | null = null;
  private draftRestored = false;
  private preferencesEdited = false;

  alias = this.auth.principal()?.userDetails ?? 'Family Member';
  text = '';
  tags = '';
  isPrivate = false;
  cadence: Cadence = 'monthly';

  readonly saving = signal(false);
  readonly savingPreferences = signal(false);
  readonly loadingPreferences = signal(false);
  readonly statusMessage = signal<string | null>(null);
  readonly statusTone = signal<'info' | 'success' | 'error'>('info');
  readonly aliasError = signal<string | null>(null);
  readonly textError = signal<string | null>(null);
  readonly voiceFile = signal<File | null>(null);
  readonly photoFile = signal<File | null>(null);

  aliasLabel(): string {
    return this.alias.trim() || 'your alias';
  }

  formatBytes(bytes: number): string {
    if (bytes < 1024) return `${bytes} B`;
    if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
    return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
  }

  onVoiceSelected(event: Event): void {
    this.selectMediaFile('voice', event);
  }

  onPhotoSelected(event: Event): void {
    this.selectMediaFile('photo', event);
  }

  private selectMediaFile(kind: 'voice' | 'photo', event: Event): void {
    const input = event.target as HTMLInputElement;
    const file = input.files?.[0] ?? null;
    if (!file) {
      this.setMediaFile(kind, null);
      return;
    }
    const maxBytes = 10 * 1024 * 1024;
    if (file.size > maxBytes) {
      input.value = '';
      this.statusTone.set('error');
      this.statusMessage.set('Choose a file smaller than 10 MB.');
      return;
    }
    const allowed =
      kind === 'voice' ? file.type.startsWith('audio/') : file.type.startsWith('image/');
    if (!allowed) {
      input.value = '';
      this.statusTone.set('error');
      this.statusMessage.set(
        kind === 'voice'
          ? 'Choose an audio file for the voice note.'
          : 'Choose an image file for the photo.',
      );
      return;
    }
    this.statusMessage.set(null);
    this.setMediaFile(kind, file);
  }

  private setMediaFile(kind: 'voice' | 'photo', file: File | null): void {
    if (kind === 'voice') {
      this.voiceFile.set(file);
    } else {
      this.photoFile.set(file);
    }
  }

  constructor() {
    effect(() => {
      const scope = this.draftScope();
      const key = scope ? memoryDraftKey(scope) : null;
      untracked(() => this.syncDraftScope(key, scope));
    });
  }

  ngOnInit(): void {
    this.syncDraftScope(
      this.draftScope() ? memoryDraftKey(this.draftScope() as MemoryDraftScope) : null,
      this.draftScope(),
    );
  }

  updateText(value: string): void {
    this.text = value;
    if (value.trim()) this.textError.set(null);
    this.persistDraft();
  }

  updateAlias(value: string): void {
    this.preferencesEdited = true;
    this.alias = value;
    if (isValidAlias(value)) this.aliasError.set(null);
    this.persistDraft();
  }

  updateTags(value: string): void {
    this.tags = value;
    this.persistDraft();
  }

  updatePrivate(value: boolean): void {
    this.isPrivate = value;
    this.persistDraft();
  }

  updateCadence(value: Cadence): void {
    this.preferencesEdited = true;
    this.cadence = value;
    this.persistDraft();
  }

  async savePreferences(): Promise<void> {
    if (this.savingPreferences()) return;
    const alias = this.alias.trim();
    if (!isValidAlias(alias)) {
      this.aliasError.set('Enter a display alias between 1 and 60 characters.');
      this.statusTone.set('error');
      this.statusMessage.set('Please fix the highlighted fields.');
      return;
    }
    const chronicleId = this.chronicleId();
    const householdId = this.session.activeHouseholdId();
    const contributorId = this.auth.activeMembership()?.contributorId;
    if (!chronicleId || !householdId || !contributorId) {
      this.statusTone.set('error');
      this.statusMessage.set('Choose a chronicle and sign in before saving preferences.');
      return;
    }
    this.savingPreferences.set(true);
    this.aliasError.set(null);
    this.statusMessage.set(null);
    try {
      const current = this.loadedContributor;
      const updated = await defaultBffClient.updateContributor(contributorId, {
        displayAlias: withAlias(current?.displayAlias, chronicleId, alias),
        promptCadence: withCadence(
          current?.promptCadence ?? current?.cadence,
          chronicleId,
          this.cadence,
        ),
        cadence: this.cadence,
      });
      this.loadedContributor = updated;
      this.alias = resolveDisplayAlias(updated.displayAlias, chronicleId) || alias;
      this.cadence = cadenceForChronicle(updated, chronicleId);
      this.statusTone.set('success');
      this.statusMessage.set('Contributor preferences saved.');
      this.persistDraft();
    } catch (err) {
      this.statusTone.set('error');
      this.statusMessage.set(
        toUserFacingMessage(err, 'We could not save your preferences. Please try again.'),
      );
    } finally {
      this.savingPreferences.set(false);
    }
  }

  useStarter(): void {
    if (!this.text.trim()) {
      this.updateText(this.starterIdea + ' ');
    }
    this.memoryText()?.nativeElement.focus();
  }

  async saveMemory(form?: NgForm): Promise<void> {
    if (this.saving()) return;
    const alias = this.alias.trim();
    const text = this.text.trim();
    const voiceFile = this.voiceFile();
    const photoFile = this.photoFile();
    const hasMedia = Boolean(voiceFile || photoFile);
    this.aliasError.set(
      isValidAlias(alias) ? null : 'Enter a display alias between 1 and 60 characters.',
    );
    this.textError.set(text || hasMedia ? null : 'Write a few words to save this memory.');
    if (this.aliasError() || this.textError()) {
      this.statusTone.set('error');
      this.statusMessage.set('Please fix the highlighted fields.');
      return;
    }

    const chronicleId = this.chronicleId();
    const contributorId = this.auth.activeMembership()?.contributorId;
    if (!chronicleId) {
      this.statusTone.set('error');
      this.statusMessage.set('Choose a chronicle before saving a memory.');
      return;
    }
    if (!contributorId) {
      this.statusTone.set('error');
      this.statusMessage.set('Please sign in before saving a memory.');
      return;
    }

    this.persistDraft();
    this.saving.set(true);
    this.statusMessage.set(null);
    const memoryText = text || (voiceFile ? 'Voice note' : 'Photo');
    let savedMemoryId: string;
    try {
      const created = await this.memorySave.save({
        chronicleId,
        contributorId,
        alias,
        text: memoryText,
        tags: parseMemoryTags(this.tags),
        isPrivate: this.isPrivate,
      });
      savedMemoryId = created.id;
    } catch (err) {
      this.statusTone.set('error');
      this.statusMessage.set(
        toUserFacingMessage(err, 'We could not save your memory. Please try again.'),
      );
      this.saving.set(false);
      return;
    }
    try {
      if (voiceFile) {
        await defaultBffClient.uploadMedia(voiceFile, {
          filename: voiceFile.name,
          memoryId: savedMemoryId,
          chronicleId,
          contributorId,
          kind: 'voice',
        });
      }
      if (photoFile) {
        await defaultBffClient.uploadMedia(photoFile, {
          filename: photoFile.name,
          memoryId: savedMemoryId,
          chronicleId,
          contributorId,
          kind: 'photo',
        });
      }
    } catch (err) {
      this.statusTone.set('error');
      this.statusMessage.set(
        toUserFacingMessage(
          err,
          'The memory was saved, but we could not upload the selected media. Please try again.',
        ),
      );
      this.saving.set(false);
      return;
    }
    this.finishSave(form, Boolean(voiceFile || photoFile), Boolean(voiceFile), Boolean(photoFile));
    this.saving.set(false);
  }

  private finishSave(
    form: NgForm | undefined,
    hasMedia: boolean,
    hasVoice: boolean,
    hasPhoto: boolean,
  ): void {
    const scope = this.draftScope();
    if (scope) clearMemoryDraft(scope);
    this.text = '';
    this.tags = '';
    this.isPrivate = false;
    this.aliasError.set(null);
    this.textError.set(null);
    this.voiceFile.set(null);
    this.photoFile.set(null);
    if (this.voiceInput()) this.voiceInput()!.nativeElement.value = '';
    if (this.photoInput()) this.photoInput()!.nativeElement.value = '';
    form?.controls['text']?.reset('');
    form?.controls['tags']?.reset('');
    form?.controls['isPrivate']?.reset(false);
    this.statusTone.set('success');
    this.statusMessage.set(this.successMessage(hasMedia, hasVoice, hasPhoto));
    queueMicrotask(() => this.memoryText()?.nativeElement.focus({ preventScroll: true }));
  }

  private successMessage(hasMedia: boolean, hasVoice: boolean, hasPhoto: boolean): string {
    if (!hasMedia) return 'Memory saved to chronicle.';
    if (hasVoice && hasPhoto) {
      return 'Memory saved with voice note queued for transcription and photo.';
    }
    if (hasVoice) return 'Memory saved with voice note queued for transcription.';
    return 'Memory saved with photo.';
  }

  private syncDraftScope(key: string | null, scope: MemoryDraftScope | null): void {
    if (key === this.lastDraftKey) return;
    if (this.lastDraftScope) clearMemoryDraft(this.lastDraftScope);
    this.lastDraftKey = key;
    this.lastDraftScope = scope;
    this.draftRestored = false;
    this.preferencesEdited = false;
    if (!scope) return;
    const draft = loadMemoryDraft(scope);
    if (draft) {
      this.draftRestored = true;
      this.applyDraft(draft);
    }
    void this.loadContributorPreferences();
  }

  private async loadContributorPreferences(): Promise<void> {
    const chronicleId = this.chronicleId();
    const householdId = this.session.activeHouseholdId();
    const contributorId = this.auth.activeMembership()?.contributorId;
    if (!chronicleId || !householdId || !contributorId) return;
    const key = `${householdId}:${chronicleId}:${contributorId}`;
    if (key === this.loadedPreferenceKey) return;
    this.loadedPreferenceKey = key;
    this.loadingPreferences.set(true);
    try {
      const contributors = await defaultBffClient.listContributors(householdId);
      if (this.loadedPreferenceKey !== key) return;
      const contributor = contributors.find((item) => item.id === contributorId);
      if (!contributor) return;
      this.loadedContributor = contributor;
      if (!this.draftRestored && !this.preferencesEdited) {
        this.alias =
          resolveDisplayAlias(contributor.displayAlias, chronicleId) ||
          contributor.name ||
          this.alias;
        this.cadence = cadenceForChronicle(contributor, chronicleId);
      }
    } catch {
      /* Preference loading is optional; defaults remain usable for capture. */
    } finally {
      if (this.loadedPreferenceKey === key) {
        this.loadingPreferences.set(false);
      }
    }
  }

  private applyDraft(draft: MemoryDraft): void {
    if (draft.alias.trim()) this.alias = draft.alias;
    this.text = draft.text;
    this.tags = draft.tags;
    this.isPrivate = draft.isPrivate;
    if (draft.cadence && CADENCE_OPTIONS.some((option) => option.value === draft.cadence)) {
      this.cadence = draft.cadence as Cadence;
    }
  }

  private persistDraft(): void {
    const scope = this.draftScope();
    if (!scope) return;
    saveMemoryDraft(scope, {
      text: this.text,
      alias: this.alias,
      tags: this.tags,
      isPrivate: this.isPrivate,
      cadence: this.cadence,
    });
  }
}
