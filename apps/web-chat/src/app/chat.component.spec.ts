import { ComponentFixture, TestBed } from '@angular/core/testing';
import { defaultBffClient } from '@memorywell/ts-lib-api-client';
import type { ChildChronicle, Contributor } from '@memorywell/ts-lib-domain';
import {
  AuthService,
  SessionContextService,
  createSessionResponse,
  sessionFetch,
} from '@memorywell/web-lib-auth';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { ChatComponent } from './chat.component';

const chronicle = {
  id: 'c1',
  householdId: 'h1',
  name: 'Mila',
  age: '3 years',
  avatar: '',
  memoryCount: 1,
  lastActivity: 'today',
} as ChildChronicle;

const contributor = {
  id: 'contributor-1',
  householdId: 'h1',
  name: 'June Hansen',
  canonicalRelation: 'Grandmother',
  displayAlias: { c1: 'Nana' },
  role: 'Owner',
  cadence: 'monthly',
} as Contributor;

describe('ChatComponent', () => {
  let fixture: ComponentFixture<ChatComponent>;
  let comp: ChatComponent;
  let session: SessionContextService;

  async function setup(
    options: { contributor?: Contributor; withContext?: boolean } = {},
  ): Promise<void> {
    const auth = TestBed.inject(AuthService);
    session = TestBed.inject(SessionContextService);
    await auth.loadSession(
      sessionFetch(
        createSessionResponse({
          role: 'Owner',
          userId: 'dev-1',
          displayName: 'Dev Parent',
          householdId: 'h1',
          contributorId: 'contributor-1',
        }),
      ),
    );
    session.setHouseholds([{ id: 'h1', name: 'Home' }]);
    session.selectHousehold('h1');
    if (options.withContext !== false) {
      session.setChronicles([chronicle]);
    }
    vi.spyOn(defaultBffClient, 'listContributors').mockResolvedValue([
      options.contributor ?? contributor,
    ]);
    vi.spyOn(defaultBffClient, 'getPendingPrompt').mockResolvedValue(null);
    fixture = TestBed.createComponent(ChatComponent);
    comp = fixture.componentInstance;
    fixture.detectChanges();
    await comp.loadContributorPreferences();
    fixture.detectChanges();
  }

  beforeEach(async () => {
    await TestBed.configureTestingModule({ imports: [ChatComponent] }).compileComponents();
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('starts with a Prompter greeting and helpful starters', () => {
    fixture = TestBed.createComponent(ChatComponent);
    comp = fixture.componentInstance;
    fixture.detectChanges();
    expect(comp.messages()).toHaveLength(1);
    expect(comp.messages()[0].sender).toBe('prompter');
    expect(comp.messages()[0].text).toContain('What is a small moment from this week');
    expect(comp.showStarters()).toBe(true);
    const buttons = fixture.nativeElement.querySelectorAll('.starter-list button');
    expect(buttons).toHaveLength(3);
    buttons[0].click();
    expect(comp.draft).toContain('A small moment from this week');
  });

  it('shows active chronicle and contributor alias context', async () => {
    await setup();
    expect(comp.chronicleName()).toBe('Mila');
    expect(comp.canonicalAlias()).toBe('Nana');
    expect(fixture.nativeElement.querySelector('.chat-context').textContent).toContain('Mila');
    expect(fixture.nativeElement.querySelector('.chat-context').textContent).toContain('Nana');
  });

  it('uses a neutral welcome and hides proactive starters when cadence is none', async () => {
    await setup({ contributor: { ...contributor, cadence: 'none' } });
    expect(comp.messages()[0].text).toContain('What would you like to reflect on today?');
    expect(comp.showStarters()).toBe(false);
    expect(fixture.nativeElement.querySelector('.starters')).toBeNull();
  });

  it('resolves paused cadence from the canonical per-chronicle promptCadence map', async () => {
    await setup({
      contributor: {
        ...contributor,
        cadence: 'monthly',
        promptCadence: { c1: 'none' },
      },
    });
    expect(comp.cadence()).toBe('none');
    expect(comp.messages()[0].text).toContain('What would you like to reflect on today?');
    expect(comp.showStarters()).toBe(false);

    vi.spyOn(defaultBffClient, 'getPendingPrompt').mockResolvedValue({
      id: 'prompt-scheduled',
      question: 'Proactive scheduled prompt',
      kind: 'checkin',
      status: 'pending',
    });
    await comp.loadPendingPrompt();
    expect(comp.messages()[0].text).not.toBe('Proactive scheduled prompt');

    vi.spyOn(defaultBffClient, 'getPendingPrompt').mockResolvedValue({
      id: 'prompt-followup',
      question: 'Follow-up about your memory?',
      kind: 'followup',
      status: 'pending',
    });
    await comp.loadPendingPrompt();
    expect(comp.messages()[0].text).toBe('Follow-up about your memory?');
  });

  it('loads a delivered pending prompt and suppresses scheduled prompts for paused cadence', async () => {
    await setup();
    vi.spyOn(defaultBffClient, 'getPendingPrompt').mockResolvedValue({
      id: 'prompt-1',
      question: 'What happened on the walk?',
      kind: 'checkin',
      status: 'delivered',
      createdAt: '2026-12-21T08:00:00.000Z',
    });
    await comp.loadPendingPrompt();
    expect(comp.messages()).toHaveLength(1);
    expect(comp.messages()[0].text).toBe('What happened on the walk?');

    await setup({ contributor: { ...contributor, cadence: 'none' } });
    vi.spyOn(defaultBffClient, 'getPendingPrompt').mockResolvedValue({
      id: 'prompt-2',
      question: 'Proactive check-in',
      kind: 'checkin',
      status: 'pending',
    });
    await comp.loadPendingPrompt();
    expect(comp.messages()[0].text).not.toBe('Proactive check-in');

    vi.spyOn(defaultBffClient, 'getPendingPrompt').mockResolvedValue({
      id: 'prompt-3',
      question: 'Follow-up about your memory?',
      kind: 'followup',
      status: 'pending',
    });
    await comp.loadPendingPrompt();
    expect(comp.messages()[0].text).toBe('Follow-up about your memory?');
  });

  it('refuses to send without active chronicle instead of using a fallback identifier', async () => {
    await setup({ withContext: false });
    const send = vi.spyOn(defaultBffClient, 'sendChatPrompt');
    comp.draft = 'A memory without a chronicle';
    await comp.send();
    expect(send).not.toHaveBeenCalled();
    expect(comp.error()).toContain('Choose a chronicle');
    expect(comp.messages()).toHaveLength(1);
  });

  it('sends a multiline message, shows the reply and explicit saved feedback', async () => {
    await setup();
    const send = vi.spyOn(defaultBffClient, 'sendChatPrompt').mockResolvedValue({
      reply: 'Thank you for sharing that memory.',
      savedMemoryId: 'memory-saved-1',
    });
    comp.draft = 'We went to the zoo.\nThe elephants were a big hit.';
    await comp.send();
    fixture.detectChanges();

    expect(send).toHaveBeenCalledWith({
      chronicleId: 'c1',
      contributorId: 'contributor-1',
      message: 'We went to the zoo.\nThe elephants were a big hit.',
    });
    expect(comp.draft).toBe('');
    expect(comp.messages()).toHaveLength(3);
    expect(comp.messages()[1].sender).toBe('user');
    expect(comp.messages()[2].text).toBe('Thank you for sharing that memory.');
    expect(fixture.nativeElement.textContent).toContain('Saved to Mila');
    expect(fixture.nativeElement.querySelectorAll('.message-row')).toHaveLength(3);
  });

  it('associates a response with the displayed prompt and clears it after success', async () => {
    await setup();
    vi.spyOn(defaultBffClient, 'getPendingPrompt').mockResolvedValue({
      id: 'prompt-displayed',
      question: 'What happened on the walk?',
      kind: 'followup',
      status: 'delivered',
      createdAt: '2026-12-21T08:00:00.000Z',
    });
    await comp.loadPendingPrompt();
    const send = vi.spyOn(defaultBffClient, 'sendChatPrompt').mockResolvedValue({
      reply: 'Thank you for sharing that memory.',
      savedMemoryId: 'memory-1',
    });
    comp.draft = 'We fed the ducks.';
    await comp.send();
    expect(send).toHaveBeenNthCalledWith(1, {
      chronicleId: 'c1',
      contributorId: 'contributor-1',
      message: 'We fed the ducks.',
      promptId: 'prompt-displayed',
    });

    comp.draft = 'A separate memory.';
    await comp.send();
    expect(send).toHaveBeenNthCalledWith(2, {
      chronicleId: 'c1',
      contributorId: 'contributor-1',
      message: 'A separate memory.',
    });
  });

  it('retains follow-up prompt ids across multiple conversation turns', async () => {
    await setup();
    vi.spyOn(defaultBffClient, 'getPendingPrompt').mockResolvedValue({
      id: 'prompt-turn-1',
      question: 'What happened first?',
      kind: 'followup',
      status: 'delivered',
      createdAt: '2026-12-21T08:00:00.000Z',
    });
    await comp.loadPendingPrompt();
    const send = vi
      .spyOn(defaultBffClient, 'sendChatPrompt')
      .mockResolvedValueOnce({
        reply: 'Follow-up one?',
        savedMemoryId: 'memory-1',
        followupPromptId: 'prompt-turn-2',
      })
      .mockResolvedValueOnce({
        reply: 'Follow-up two?',
        savedMemoryId: 'memory-2',
        followupPromptId: 'prompt-turn-3',
      })
      .mockResolvedValueOnce({
        reply: 'Thank you.',
        savedMemoryId: 'memory-3',
        followupPromptId: 'prompt-turn-4',
      });

    comp.draft = 'First answer';
    await comp.send();
    const firstReply = comp.messages()[comp.messages().length - 1];
    expect(firstReply.id).toBe('prompt-turn-2');
    expect(firstReply.followupPromptId).toBe('prompt-turn-2');

    comp.draft = 'Second answer';
    await comp.send();
    expect(send).toHaveBeenNthCalledWith(2, {
      chronicleId: 'c1',
      contributorId: 'contributor-1',
      message: 'Second answer',
      promptId: 'prompt-turn-2',
    });

    comp.draft = 'Third answer';
    await comp.send();
    expect(send).toHaveBeenNthCalledWith(3, {
      chronicleId: 'c1',
      contributorId: 'contributor-1',
      message: 'Third answer',
      promptId: 'prompt-turn-3',
    });
    expect(comp.messages()[comp.messages().length - 1].followupPromptId).toBe('prompt-turn-4');
  });

  it('retries the same displayed prompt association after a failed send', async () => {
    await setup();
    vi.spyOn(defaultBffClient, 'getPendingPrompt').mockResolvedValue({
      id: 'prompt-retry',
      question: 'What do you remember?',
      kind: 'followup',
      status: 'pending',
      createdAt: '2026-12-21T08:00:00.000Z',
    });
    await comp.loadPendingPrompt();
    const send = vi
      .spyOn(defaultBffClient, 'sendChatPrompt')
      .mockRejectedValueOnce(new Error('network'))
      .mockResolvedValueOnce({
        reply: 'Tell me more.',
        savedMemoryId: 'memory-2',
      });
    comp.draft = 'The porch light.';
    await comp.send();
    expect(comp.failedSend()).toMatchObject({
      text: 'The porch light.',
      promptId: 'prompt-retry',
    });
    await comp.retryFailed();
    expect(send).toHaveBeenCalledTimes(2);
    expect(send).toHaveBeenNthCalledWith(1, {
      chronicleId: 'c1',
      contributorId: 'contributor-1',
      message: 'The porch light.',
      promptId: 'prompt-retry',
    });
    expect(send).toHaveBeenNthCalledWith(2, {
      chronicleId: 'c1',
      contributorId: 'contributor-1',
      message: 'The porch light.',
      promptId: 'prompt-retry',
    });
  });

  it('prevents duplicate sends while a request is in progress', async () => {
    await setup();
    let resolveSend: (value: { reply: string }) => void = () => undefined;
    const pending = new Promise<{ reply: string }>((resolve) => {
      resolveSend = resolve;
    });
    const send = vi.spyOn(defaultBffClient, 'sendChatPrompt').mockReturnValue(pending);
    comp.draft = 'First message';
    const first = comp.send();
    comp.draft = 'Duplicate message';
    const second = comp.send();
    expect(send).toHaveBeenCalledTimes(1);
    expect(comp.messages().filter((message) => message.sender === 'user')).toHaveLength(1);
    resolveSend({ reply: 'Reply once.' });
    await Promise.all([first, second]);
    expect(send).toHaveBeenCalledTimes(1);
    expect(comp.messages().filter((message) => message.sender === 'prompter')).toHaveLength(2);
  });

  it('shows a friendly fallback, preserves the input and retries without duplicating history', async () => {
    await setup();
    const send = vi
      .spyOn(defaultBffClient, 'sendChatPrompt')
      .mockRejectedValueOnce(new Error('socket exploded'))
      .mockResolvedValueOnce({ reply: 'Here is your reply.', savedMemoryId: 'saved-1' });
    comp.draft = 'Tell me about the garden';
    await comp.send();
    fixture.detectChanges();

    expect(comp.error()).toBe('We could not reach Prompter. Please try again.');
    expect(comp.error()).not.toContain('socket exploded');
    expect(comp.draft).toBe('Tell me about the garden');
    expect(comp.failedSend()).toMatchObject({ text: 'Tell me about the garden' });
    expect(comp.messages().filter((message) => message.sender === 'user')).toHaveLength(1);
    expect(fixture.nativeElement.textContent).toContain('Retry sending');

    await comp.retryFailed();
    fixture.detectChanges();
    expect(send).toHaveBeenCalledTimes(2);
    expect(comp.error()).toBeNull();
    expect(comp.failedSend()).toBeNull();
    expect(comp.messages().filter((message) => message.sender === 'user')).toHaveLength(1);
    expect(comp.messages().filter((message) => message.sender === 'prompter')).toHaveLength(2);
  });

  it('saves an unsaved reply only after confirmed persistence and prevents duplicates', async () => {
    await setup();
    vi.spyOn(defaultBffClient, 'sendChatPrompt').mockResolvedValue({
      reply: 'That sounds like a lovely afternoon.',
    });
    const create = vi.spyOn(defaultBffClient, 'createMemory').mockResolvedValue({
      id: 'm1',
      chronicleId: 'c1',
      authorName: 'Dev Parent',
      authorAlias: 'Nana',
      authorRelation: 'Family',
      date: '2026-12-20',
      text: 'We built a leaf fort.',
    });
    comp.draft = 'We built a leaf fort.';
    await comp.send();
    fixture.detectChanges();

    const reply = comp.messages()[2];
    expect(reply.savedMemoryId).toBeUndefined();
    const saveButton = fixture.nativeElement.querySelector('.save-row button') as HTMLButtonElement;
    expect(saveButton.textContent).toContain('Save as memory');
    expect(fixture.nativeElement.textContent).not.toContain('Saved to Mila');

    await comp.saveReply(reply);
    fixture.detectChanges();
    expect(create).toHaveBeenCalledWith({
      chronicleId: 'c1',
      contributorId: 'contributor-1',
      alias: 'Nana',
      text: 'We built a leaf fort.',
      tags: undefined,
      isPrivate: undefined,
    });
    expect(fixture.nativeElement.textContent).toContain('Saved to Mila');
    await comp.saveReply(reply);
    expect(create).toHaveBeenCalledTimes(1);
  });

  it('keeps an unsaved reply retryable when saving fails', async () => {
    await setup();
    vi.spyOn(defaultBffClient, 'sendChatPrompt').mockResolvedValue({ reply: 'A reply.' });
    const create = vi
      .spyOn(defaultBffClient, 'createMemory')
      .mockRejectedValueOnce(new Error('write failed'))
      .mockResolvedValueOnce({
        id: 'm1',
        chronicleId: 'c1',
        authorName: 'Dev Parent',
        authorAlias: 'Nana',
        authorRelation: 'Family',
        date: '2026-12-20',
        text: 'A saved story.',
      });
    comp.draft = 'A saved story.';
    await comp.send();
    const reply = comp.messages()[2];

    await comp.saveReply(reply);
    fixture.detectChanges();
    expect(comp.error()).toBe('We could not save this memory. Please try again.');
    expect(fixture.nativeElement.textContent).not.toContain('Saved to Mila');
    const retry = fixture.nativeElement.querySelector('.save-row button') as HTMLButtonElement;
    expect(retry.textContent).toContain('Retry saving memory');

    await comp.saveReply(reply);
    fixture.detectChanges();
    expect(create).toHaveBeenCalledTimes(2);
    expect(fixture.nativeElement.textContent).toContain('Saved to Mila');
  });

  it('sends on Enter and keeps Shift+Enter for a new line', async () => {
    await setup();
    const send = vi.spyOn(comp, 'send').mockResolvedValue();
    const enter = new KeyboardEvent('keydown', { key: 'Enter', cancelable: true });
    comp.onComposerKeydown(enter);
    expect(enter.defaultPrevented).toBe(true);
    const shiftEnter = new KeyboardEvent('keydown', {
      key: 'Enter',
      shiftKey: true,
      cancelable: true,
    });
    comp.onComposerKeydown(shiftEnter);
    expect(shiftEnter.defaultPrevented).toBe(false);
    await Promise.resolve();
    expect(send).toHaveBeenCalledTimes(1);
  });
});
