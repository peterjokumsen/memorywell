import { TextFieldModule } from '@angular/cdk/text-field';
import {
  ChangeDetectionStrategy,
  Component,
  ElementRef,
  OnInit,
  computed,
  inject,
  signal,
  viewChild,
} from '@angular/core';
import { FormsModule } from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { MatCardModule } from '@angular/material/card';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatInputModule } from '@angular/material/input';
import { defaultBffClient, toUserFacingMessage } from '@memorywell/ts-lib-api-client';
import {
  cadenceForChronicle,
  resolveDisplayAlias,
  type Cadence,
  type ChatMessage,
} from '@memorywell/ts-lib-domain';
import { AuthService, MemorySaveService, SessionContextService } from '@memorywell/web-lib-auth';
import {
  ContributorAvatarComponent,
  PageHeaderComponent,
  StatusBannerComponent,
} from '@memorywell/web-lib-ui';

interface MessageMeta {
  sourceText: string;
  saveState: 'idle' | 'saving' | 'saved' | 'error';
}

interface FailedSend {
  text: string;
  chronicleId: string;
  promptId?: string | null;
}

const PROACTIVE_WELCOME =
  'What is a small moment from this week you would love for them to remember years from now?';
const PAUSED_WELCOME =
  'What would you like to reflect on today? Share a memory or ask a follow-up whenever you are ready.';

@Component({
  selector: 'mw-chat',
  standalone: true,
  imports: [
    FormsModule,
    TextFieldModule,
    MatButtonModule,
    MatCardModule,
    MatFormFieldModule,
    MatInputModule,
    ContributorAvatarComponent,
    PageHeaderComponent,
    StatusBannerComponent,
  ],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <mw-page-header title="Prompter Chat" [subtitle]="subtitle()" />

    <div class="chat-context" role="group" aria-label="Conversation context">
      <span class="context-chip">
        <span class="context-label">Chronicle</span>
        <strong>{{ chronicleName() }}</strong>
      </span>
      @if (canonicalAlias()) {
        <span class="context-chip">
          <span class="context-label">Contributing as</span>
          <strong>{{ canonicalAlias() }}</strong>
        </span>
      }
    </div>

    <mw-status-banner [message]="error()" tone="error" />

    @if (failedSend(); as failed) {
      <div class="retry-panel" role="alert">
        <p>Your message was not sent. It is still here so you can try again.</p>
        <button mat-stroked-button type="button" [disabled]="sending()" (click)="retryFailed()">
          {{ sending() ? 'Retrying…' : 'Retry sending' }}
        </button>
      </div>
    }

    <mat-card appearance="outlined" class="chat-card">
      <mat-card-content class="chat-body">
        <ol
          #messagesContainer
          class="messages"
          aria-label="Conversation with Prompter"
          aria-live="polite"
        >
          @for (msg of messages(); track msg.id) {
            <li
              class="message-row"
              [class.message-row--user]="msg.sender === 'user'"
              [attr.aria-label]="msg.sender === 'prompter' ? 'Prompter message' : 'Your message'"
            >
              <div class="message-meta">
                <mw-contributor-avatar
                  [name]="msg.sender === 'prompter' ? 'Prompter' : userName()"
                  size="sm"
                />
                <span class="message-sender">{{
                  msg.sender === 'prompter' ? 'Prompter' : 'You'
                }}</span>
                <time class="message-time" [attr.datetime]="msg.timestamp">
                  {{ formatTime(msg.timestamp) }}
                </time>
              </div>
              <div class="bubble" [class.bubble--user]="msg.sender === 'user'">
                {{ msg.text }}
              </div>
              @if (msg.sender === 'prompter') {
                @if (metaFor(msg.id)?.saveState === 'saved' || msg.savedMemoryId) {
                  <p class="saved-note" role="status">Saved to {{ chronicleName() }}</p>
                } @else if (metaFor(msg.id); as meta) {
                  <div class="save-row">
                    <button
                      mat-stroked-button
                      type="button"
                      [disabled]="meta.saveState === 'saving'"
                      (click)="saveReply(msg)"
                    >
                      {{
                        meta.saveState === 'saving'
                          ? 'Saving…'
                          : meta.saveState === 'error'
                            ? 'Retry saving memory'
                            : 'Save as memory'
                      }}
                    </button>
                  </div>
                }
              }
            </li>
          }
          @if (sending()) {
            <li class="message-row message-row--prompter">
              <p class="sending-note" role="status">Prompter is thinking…</p>
            </li>
          }
        </ol>

        @if (showStarters()) {
          <section class="starters" aria-label="Conversation starters">
            <p class="starters-label">Need a gentle place to start?</p>
            <div class="starter-list">
              @for (starter of starters; track starter) {
                <button mat-stroked-button type="button" (click)="useStarter(starter)">
                  {{ starter }}
                </button>
              }
            </div>
          </section>
        }
      </mat-card-content>

      <form class="composer" (ngSubmit)="send()">
        <mat-form-field appearance="outline" class="composer-field">
          <mat-label>Message to Prompter</mat-label>
          <textarea
            #composerInput
            matInput
            name="draft"
            rows="1"
            cdkTextareaAutosize
            [cdkAutosizeMinRows]="1"
            [cdkAutosizeMaxRows]="5"
            [(ngModel)]="draft"
            placeholder="Tell me about..."
            aria-describedby="composer-help"
            (keydown)="onComposerKeydown($event)"
          ></textarea>
          <mat-hint id="composer-help">Enter sends · Shift+Enter adds a new line</mat-hint>
        </mat-form-field>
        <button mat-flat-button color="primary" type="submit" [disabled]="sending()">
          {{ sending() ? 'Sending…' : 'Send' }}
        </button>
      </form>
    </mat-card>
  `,
  styles: [
    `
      .chat-context {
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
      .retry-panel {
        display: flex;
        flex-wrap: wrap;
        align-items: center;
        justify-content: space-between;
        gap: var(--mw-space-3);
        margin-bottom: var(--mw-space-4);
        padding: var(--mw-space-3) var(--mw-space-4);
        border: 1px solid var(--mw-warning);
        border-radius: var(--mw-radius-md);
        background: var(--mw-warning-bg);
        color: var(--mw-warning);
      }
      .retry-panel p {
        margin: 0;
      }
      .chat-card {
        min-width: 0;
        border: 1px solid var(--mw-border);
        border-radius: var(--mw-radius-card);
        background: var(--mw-surface);
        box-shadow: var(--mw-elevation-1);
      }
      .chat-body {
        display: flex;
        flex-direction: column;
        gap: var(--mw-space-4);
      }
      .messages {
        display: flex;
        flex-direction: column;
        gap: var(--mw-space-4);
        max-height: min(52vh, 30rem);
        margin: 0;
        padding: 0 var(--mw-space-1) 0 0;
        overflow-y: auto;
        list-style: none;
      }
      .message-row {
        display: flex;
        flex-direction: column;
        align-items: flex-start;
        gap: var(--mw-space-2);
        min-width: 0;
        max-width: min(86%, 46rem);
      }
      .message-row--user {
        align-self: flex-end;
        align-items: flex-end;
      }
      .message-meta {
        display: flex;
        align-items: center;
        gap: var(--mw-space-2);
        color: var(--mw-text-muted);
        font-size: var(--mw-font-size-xs);
      }
      .message-sender {
        color: var(--mw-text);
        font-weight: var(--mw-font-weight-semibold);
      }
      .message-time {
        white-space: nowrap;
      }
      .bubble {
        padding: var(--mw-space-3) var(--mw-space-4);
        border: 1px solid var(--mw-border);
        border-radius: var(--mw-radius-md) var(--mw-radius-lg) var(--mw-radius-lg)
          var(--mw-radius-lg);
        background: var(--mw-surface-variant);
        color: var(--mw-text);
        line-height: var(--mw-line-height-relaxed);
        overflow-wrap: anywhere;
      }
      .bubble--user {
        border-color: var(--mw-primary);
        border-radius: var(--mw-radius-lg) var(--mw-radius-md) var(--mw-radius-lg)
          var(--mw-radius-lg);
        background: var(--mw-primary);
        color: var(--mw-on-primary);
      }
      .saved-note {
        margin: 0;
        color: var(--mw-success);
        font-size: var(--mw-font-size-sm);
        font-weight: var(--mw-font-weight-medium);
      }
      .save-row {
        display: flex;
        flex-wrap: wrap;
        gap: var(--mw-space-2);
      }
      .sending-note {
        margin: 0;
        color: var(--mw-text-muted);
        font-style: italic;
      }
      .starters {
        padding: var(--mw-space-3);
        border: 1px solid var(--mw-border);
        border-radius: var(--mw-radius-md);
        background: var(--mw-bg);
      }
      .starters-label {
        margin: 0 0 var(--mw-space-2);
        color: var(--mw-text-muted);
        font-size: var(--mw-font-size-sm);
      }
      .starter-list {
        display: flex;
        flex-wrap: wrap;
        gap: var(--mw-space-2);
      }
      .composer {
        position: sticky;
        bottom: 0;
        z-index: 5;
        display: flex;
        flex-wrap: wrap;
        align-items: flex-start;
        gap: var(--mw-space-3);
        padding: var(--mw-space-4) var(--mw-space-4) var(--mw-space-3);
        border-top: 1px solid var(--mw-border);
        border-radius: 0 0 var(--mw-radius-card) var(--mw-radius-card);
        background: var(--mw-surface);
      }
      .composer-field {
        flex: 1 1 14rem;
        min-width: 0;
      }
      .composer button {
        min-height: var(--mw-touch-target);
      }
      @media (max-width: 767.98px) {
        .message-row {
          max-width: 94%;
        }
        .messages {
          max-height: min(46vh, 26rem);
        }
        .composer {
          bottom: calc(72px + env(safe-area-inset-bottom));
          padding: var(--mw-space-3);
        }
        .composer button {
          min-width: 44px;
          min-height: 44px;
        }
      }
    `,
  ],
})
export class ChatComponent implements OnInit {
  private readonly auth = inject(AuthService);
  private readonly session = inject(SessionContextService);
  private readonly memorySave = inject(MemorySaveService);
  private readonly composerInput = viewChild<ElementRef<HTMLTextAreaElement>>('composerInput');
  private readonly messagesContainer = viewChild<ElementRef<HTMLOListElement>>('messagesContainer');

  readonly starters = [
    'A small moment from this week I want to remember…',
    'A family tradition I hope they keep…',
    'A first they will love hearing about…',
  ];

  readonly cadence = signal<Cadence | null>(null);
  readonly messages = signal<ChatMessage[]>([
    {
      id: 'welcome',
      sender: 'prompter',
      text: PROACTIVE_WELCOME,
      timestamp: new Date().toISOString(),
    },
  ]);
  readonly sending = signal(false);
  readonly error = signal<string | null>(null);
  readonly failedSend = signal<FailedSend | null>(null);
  readonly messageMeta = signal<Record<string, MessageMeta>>({});
  readonly canonicalAlias = signal<string | null>(null);
  private aliasFallback = this.auth.principal()?.userDetails ?? 'Family Member';
  private activePromptId: string | null = null;
  draft = '';

  readonly chronicleId = computed(() => this.session.activeChronicleId());
  readonly chronicleName = computed(
    () => this.session.activeChronicle()?.name ?? 'your family chronicle',
  );
  readonly subtitle = computed(() =>
    this.chronicleId()
      ? `A gentle companion for telling ${this.chronicleName()}’s story.`
      : 'A gentle companion for reflecting on family memories.',
  );
  readonly userName = computed(() => this.auth.principal()?.userDetails ?? 'You');
  readonly showStarters = computed(
    () =>
      this.cadence() !== 'none' && this.messages().length === 1 && !this.sending() && !this.error(),
  );

  ngOnInit(): void {
    void this.initializeChat();
  }

  private async initializeChat(): Promise<void> {
    await this.loadContributorPreferences();
    await this.loadPendingPrompt();
  }

  async loadPendingPrompt(): Promise<void> {
    const chronicleId = this.chronicleId();
    const contributorId = this.auth.activeMembership()?.contributorId;
    if (!chronicleId || !contributorId) return;
    try {
      const prompt = await defaultBffClient.getPendingPrompt(chronicleId, contributorId);
      if (!prompt?.question) return;
      if (this.cadence() === 'none' && prompt.kind !== 'followup') return;
      if (this.messages().some((message) => message.id === prompt.id)) return;
      this.activePromptId = prompt.id;
      this.messages.set([
        {
          id: prompt.id,
          sender: 'prompter',
          text: prompt.question,
          timestamp: prompt.createdAt ?? new Date().toISOString(),
        },
      ]);
      this.scrollToLatest();
    } catch {
      /* Prompt delivery is optional when the endpoint is unavailable. */
    }
  }

  async loadContributorPreferences(): Promise<void> {
    const householdId = this.session.activeHouseholdId();
    const contributorId = this.auth.activeMembership()?.contributorId;
    if (!householdId || !contributorId) return;
    try {
      const contributors = await defaultBffClient.listContributors(householdId);
      const contributor = contributors.find((item) => item.id === contributorId);
      if (!contributor) return;
      const cadence = cadenceForChronicle(contributor, this.chronicleId());
      this.cadence.set(cadence);
      const alias =
        resolveDisplayAlias(contributor.displayAlias, this.chronicleId()) ||
        contributor.name ||
        this.aliasFallback;
      this.canonicalAlias.set(alias);
      this.aliasFallback = alias;
      if (cadence === 'none' && this.messages().length === 1) {
        this.messages.update((items) =>
          items.map((item) => (item.id === 'welcome' ? { ...item, text: PAUSED_WELCOME } : item)),
        );
      }
    } catch {
      /* Preferences are optional context for the conversation UI. */
    }
  }

  useStarter(starter: string): void {
    this.draft = starter;
    queueMicrotask(() => this.composerInput()?.nativeElement.focus());
  }

  onComposerKeydown(event: KeyboardEvent): void {
    if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) {
      event.preventDefault();
      void this.send();
    }
  }

  async send(): Promise<void> {
    if (this.sending()) return;
    const text = this.draft.trim();
    if (!text) return;
    if (!this.chronicleId()) {
      this.error.set('Choose a chronicle before chatting with Prompter.');
      return;
    }
    if (!this.auth.principal()?.userId || !this.auth.activeMembership()?.contributorId) {
      this.error.set('Please sign in to chat with Prompter.');
      return;
    }

    this.appendUserMessage(text);
    this.draft = '';
    this.failedSend.set(null);
    await this.requestReply(text);
  }

  async retryFailed(): Promise<void> {
    const failed = this.failedSend();
    if (!failed || this.sending()) return;
    await this.requestReply(failed.text, failed);
  }

  async saveReply(message: ChatMessage): Promise<void> {
    const meta = this.messageMeta()[message.id];
    if (!meta || meta.saveState === 'saving' || meta.saveState === 'saved') return;
    const chronicleId = this.chronicleId();
    const contributorId = this.auth.activeMembership()?.contributorId;
    if (!chronicleId) {
      this.error.set('Choose a chronicle before saving this memory.');
      return;
    }
    if (!contributorId) {
      this.error.set('Please sign in before saving this memory.');
      return;
    }
    this.updateMeta(message.id, { ...meta, saveState: 'saving' });
    this.error.set(null);
    try {
      await this.memorySave.save({
        chronicleId,
        contributorId,
        alias: this.aliasFallback,
        text: meta.sourceText,
      });
      this.updateMeta(message.id, { ...meta, saveState: 'saved' });
    } catch (err) {
      this.updateMeta(message.id, { ...meta, saveState: 'error' });
      this.error.set(toUserFacingMessage(err, 'We could not save this memory. Please try again.'));
    }
  }

  formatTime(timestamp: string): string {
    const date = new Date(timestamp);
    if (Number.isNaN(date.getTime())) return '';
    return new Intl.DateTimeFormat(undefined, {
      hour: 'numeric',
      minute: '2-digit',
    }).format(date);
  }

  metaFor(messageId: string): MessageMeta | undefined {
    return this.messageMeta()[messageId];
  }

  private appendUserMessage(text: string): void {
    this.messages.update((list) => [
      ...list,
      { id: crypto.randomUUID(), sender: 'user', text, timestamp: new Date().toISOString() },
    ]);
    this.scrollToLatest();
  }

  private async requestReply(text: string, failed?: FailedSend): Promise<void> {
    const contributorId = this.auth.activeMembership()?.contributorId;
    const chronicleId = failed?.chronicleId ?? this.chronicleId();
    if (!contributorId || !chronicleId) {
      this.error.set('Your session or chronicle is unavailable. Please refresh and try again.');
      return;
    }
    const promptId = failed ? failed.promptId : this.activePromptId;
    this.sending.set(true);
    this.error.set(null);
    try {
      const payload = {
        chronicleId,
        contributorId,
        message: text,
        ...(promptId ? { promptId } : {}),
      };
      const res = await defaultBffClient.sendChatPrompt(payload);
      const followupPromptId = res.followupPromptId?.trim() || undefined;
      if (followupPromptId) this.activePromptId = followupPromptId;
      else if (promptId && this.activePromptId === promptId) this.activePromptId = null;
      const replyId = followupPromptId ?? crypto.randomUUID();
      this.messages.update((list) => [
        ...list,
        {
          id: replyId,
          sender: 'prompter',
          text: res.reply,
          timestamp: new Date().toISOString(),
          savedMemoryId: res.savedMemoryId,
          ...(followupPromptId ? { followupPromptId } : {}),
        },
      ]);
      if (!res.savedMemoryId) {
        this.updateMeta(replyId, { sourceText: text, saveState: 'idle' });
      }
      this.failedSend.set(null);
      this.scrollToLatest();
    } catch (err) {
      this.error.set(toUserFacingMessage(err, 'We could not reach Prompter. Please try again.'));
      this.failedSend.set({ text, chronicleId, promptId });
      if (!this.draft.trim()) this.draft = text;
    } finally {
      this.sending.set(false);
    }
  }

  private updateMeta(messageId: string, meta: MessageMeta): void {
    this.messageMeta.update((current) => ({ ...current, [messageId]: meta }));
  }

  private scrollToLatest(): void {
    queueMicrotask(() => {
      const container = this.messagesContainer()?.nativeElement;
      if (container) container.scrollTop = container.scrollHeight;
    });
  }
}
