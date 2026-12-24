import { TestBed } from '@angular/core/testing';
import { defaultBffClient } from '@memorywell/ts-lib-api-client';
import { AuthService, createSessionResponse, sessionFetch } from '@memorywell/web-lib-auth';
import { vi } from 'vitest';
import { ChatComponent } from './chat.component';

describe('ChatComponent', () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('starts with a Prompter greeting', () => {
    const fixture = TestBed.createComponent(ChatComponent);
    expect(fixture.componentInstance.messages()).toHaveLength(1);
    expect(fixture.componentInstance.messages()[0].sender).toBe('prompter');
  });

  it('shows a friendly fallback without raw error text when sending fails', async () => {
    vi.spyOn(defaultBffClient, 'sendChatPrompt').mockRejectedValue(new Error('socket exploded'));
    await TestBed.inject(AuthService).loadSession(
      sessionFetch(
        createSessionResponse({ role: 'Owner', userId: 'dev-1', displayName: 'Dev Parent' }),
      ),
    );
    const fixture = TestBed.createComponent(ChatComponent);
    const comp = fixture.componentInstance;
    comp.draft = 'Tell me about the garden';
    await comp.send();
    expect(comp.error()).toBe('We could not reach Prompter. Please try again.');
    expect(comp.error()).not.toContain('socket exploded');
  });
});
