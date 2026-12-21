import { ChangeDetectionStrategy, Component, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { MatCardModule } from '@angular/material/card';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatInputModule } from '@angular/material/input';
import { defaultBffClient, toUserFacingMessage } from '@memorywell/ts-lib-api-client';
import type { ChatMessage } from '@memorywell/ts-lib-domain';
import { AuthService, SessionContextService } from '@memorywell/web-lib-auth';
import { PageHeaderComponent, StatusBannerComponent } from '@memorywell/web-lib-ui';

@Component({
  selector: 'mw-chat',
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
      title="Prompter Chat"
      subtitle="Reflect on a memory with the MemoryWell Prompter."
    />

    <mw-status-banner [message]="error()" tone="error" />

    <mat-card appearance="outlined" class="chat-card">
      <mat-card-content class="messages">
        @for (msg of messages(); track msg.id) {
          <div class="message" [class.message--user]="msg.sender === 'user'">
            <strong>{{ msg.sender === 'prompter' ? 'Prompter' : 'You' }}:</strong>
            <span>{{ msg.text }}</span>
          </div>
        }
      </mat-card-content>

      <form (ngSubmit)="send()" class="chat-input">
        <mat-form-field appearance="outline" class="input-field">
          <mat-label>Share your memory or reply</mat-label>
          <input matInput name="draft" [(ngModel)]="draft" placeholder="Tell me about..." />
        </mat-form-field>
        <button mat-flat-button color="primary" type="submit" [disabled]="sending()">
          {{ sending() ? 'Sending…' : 'Send' }}
        </button>
      </form>
    </mat-card>
  `,
  styles: [
    `
      .chat-card {
        border-radius: var(--mw-radius-card);
        padding: 1rem;
      }
      .messages {
        display: flex;
        flex-direction: column;
        gap: 0.75rem;
        max-height: 400px;
        overflow-y: auto;
        margin-bottom: 1rem;
      }
      .message {
        padding: 0.75rem 1rem;
        border-radius: 12px;
        background: var(--mw-surface-variant);
        display: flex;
        gap: 0.5rem;
        flex-wrap: wrap;
        overflow-wrap: anywhere;
      }
      .message--user {
        background: var(--mw-sage-100);
        align-self: flex-end;
      }
      .chat-input {
        display: flex;
        flex-wrap: wrap;
        gap: 0.75rem;
        align-items: center;
      }
      .input-field {
        flex: 1 1 220px;
        min-width: 0;
      }
      @media (max-width: 640px) {
        .chat-input {
          flex-direction: column;
          align-items: stretch;
        }
        .chat-input button {
          align-self: flex-start;
          min-height: 44px;
        }
      }
    `,
  ],
})
export class ChatComponent {
  private readonly auth = inject(AuthService);
  private readonly session = inject(SessionContextService);

  readonly messages = signal<ChatMessage[]>([
    {
      id: 'welcome',
      sender: 'prompter',
      text: 'What is a small moment from this week you would love for them to remember years from now?',
      timestamp: new Date().toISOString(),
    },
  ]);
  readonly sending = signal(false);
  readonly error = signal<string | null>(null);
  draft = '';

  private requireContributorId(): string {
    const userId = this.auth.principal()?.userId;
    if (!userId) {
      throw new Error('Authentication required');
    }
    return userId;
  }

  async send(): Promise<void> {
    const text = this.draft.trim();
    if (!text) return;
    if (!this.auth.principal()?.userId) {
      this.error.set('Please sign in to chat with Prompter.');
      return;
    }

    this.messages.update((list) => [
      ...list,
      { id: crypto.randomUUID(), sender: 'user', text, timestamp: new Date().toISOString() },
    ]);
    this.draft = '';
    this.sending.set(true);
    this.error.set(null);

    try {
      const res = await defaultBffClient.sendChatPrompt({
        chronicleId: this.session.activeChronicleId() ?? 'default',
        contributorId: this.requireContributorId(),
        message: text,
      });
      this.messages.update((list) => [
        ...list,
        {
          id: crypto.randomUUID(),
          sender: 'prompter',
          text: res.reply,
          timestamp: new Date().toISOString(),
          savedMemoryId: res.savedMemoryId,
        },
      ]);
    } catch (err) {
      this.error.set(toUserFacingMessage(err, 'We could not reach Prompter. Please try again.'));
    } finally {
      this.sending.set(false);
    }
  }
}
