import { ComponentFixture, TestBed } from '@angular/core/testing';
import { NgForm } from '@angular/forms';
import { By } from '@angular/platform-browser';
import { provideRouter } from '@angular/router';
import {
  ApiError,
  defaultBffClient,
  friendlyMessageForStatus,
} from '@memorywell/ts-lib-api-client';
import { memoryDraftKey, type Contributor } from '@memorywell/ts-lib-domain';
import {
  AuthService,
  SessionContextService,
  createSessionResponse,
  sessionFetch,
} from '@memorywell/web-lib-auth';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { CaptureComponent } from './capture.component';

describe('CaptureComponent', () => {
  let fixture: ComponentFixture<CaptureComponent>;
  let comp: CaptureComponent;
  let session: SessionContextService;
  let auth: AuthService;

  async function setup(
    options: {
      role?: 'Owner' | 'Full Contributor';
      withChronicle?: boolean;
      contributor?: Contributor;
      contributorsPromise?: Promise<Contributor[]>;
    } = {},
  ) {
    auth = TestBed.inject(AuthService);
    session = TestBed.inject(SessionContextService);
    vi.spyOn(defaultBffClient, 'listContributors').mockReturnValue(
      options.contributorsPromise ??
        Promise.resolve([
          options.contributor ??
            ({
              id: 'c1',
              householdId: 'h1',
              name: 'Dev Parent',
              canonicalRelation: 'Family',
              displayAlias: { c1: 'Nana' },
              role: options.role ?? 'Full Contributor',
              cadence: 'monthly',
            } as Contributor),
        ]),
    );
    await auth.loadSession(
      sessionFetch(
        createSessionResponse({
          role: options.role ?? 'Full Contributor',
          userId: 'capture-user-1',
          displayName: 'Dev Parent',
          householdId: 'h1',
          contributorId: 'c1',
        }),
      ),
    );
    session.setHouseholds([{ id: 'h1', name: 'Home' }]);
    session.selectHousehold('h1');
    if (options.withChronicle !== false) {
      session.setChronicles([
        {
          id: 'c1',
          name: 'Mila',
          age: '3 years',
          avatar: '',
          memoryCount: 1,
          lastActivity: 'today',
        },
      ]);
    }
    fixture = TestBed.createComponent(CaptureComponent);
    comp = fixture.componentInstance;
    fixture.detectChanges();
    await Promise.resolve();
    await Promise.resolve();
    fixture.detectChanges();
    return fixture;
  }

  function ngForm(): NgForm {
    const formDebug = fixture.debugElement.query(By.css('form'));
    return formDebug.injector.get(NgForm);
  }

  beforeEach(async () => {
    sessionStorage.clear();
    await TestBed.configureTestingModule({
      imports: [CaptureComponent],
      providers: [provideRouter([])],
    }).compileComponents();
  });

  afterEach(() => {
    vi.restoreAllMocks();
    sessionStorage.clear();
  });

  it('does not overwrite an alias edit made while preferences are loading', async () => {
    let resolveContributors: (value: Contributor[]) => void = () => undefined;
    const pending = new Promise<Contributor[]>((resolve) => {
      resolveContributors = resolve;
    });
    await setup({ contributorsPromise: pending });
    comp.updateAlias('Nana');
    resolveContributors([
      {
        id: 'c1',
        householdId: 'h1',
        name: 'Dev Parent',
        canonicalRelation: 'Family',
        displayAlias: { c1: 'Grandma June' },
        role: 'Full Contributor',
        cadence: 'none',
      } as Contributor,
    ]);
    await Promise.resolve();
    await Promise.resolve();
    expect(comp.alias).toBe('Nana');
    expect(comp.cadence).toBe('monthly');
  });

  it('loads canonical per-chronicle cadence and saves preferences explicitly', async () => {
    const existing = {
      id: 'c1',
      householdId: 'h1',
      name: 'Dev Parent',
      canonicalRelation: 'Family',
      displayAlias: { c1: 'Granny', c2: 'Granny Two' },
      role: 'Full Contributor',
      cadence: 'monthly',
      promptCadence: { c1: 'weekly', c2: 'none' },
    } as Contributor;
    await setup({ contributor: existing });
    expect(comp.alias).toBe('Granny');
    expect(comp.cadence).toBe('weekly');

    const updated = {
      ...existing,
      displayAlias: { c1: 'Nana', c2: 'Granny Two' },
      promptCadence: { c1: 'special-occasions', c2: 'none' },
      cadence: 'special-occasions',
    } as Contributor;
    const update = vi.spyOn(defaultBffClient, 'updateContributor').mockResolvedValue(updated);
    comp.updateAlias('Nana');
    comp.updateCadence('special-occasions');
    await comp.savePreferences();
    fixture.detectChanges();

    expect(update).toHaveBeenCalledWith('c1', {
      displayAlias: { c1: 'Nana', c2: 'Granny Two' },
      promptCadence: { c1: 'special-occasions', c2: 'none' },
      cadence: 'special-occasions',
    });
    expect(comp.alias).toBe('Nana');
    expect(comp.cadence).toBe('special-occasions');
    expect(comp.statusTone()).toBe('success');
    expect(comp.statusMessage()).toBe('Contributor preferences saved.');

    vi.spyOn(defaultBffClient, 'createMemory').mockResolvedValue({
      id: 'm1',
      chronicleId: 'c1',
      authorName: 'Dev Parent',
      authorAlias: 'Nana',
      authorRelation: 'Family',
      date: '2026-12-20',
      text: 'Preferences stay independent.',
    });
    comp.updateText('Preferences stay independent.');
    await comp.saveMemory();
    expect(update).toHaveBeenCalledTimes(1);
  });

  it('shows a meaningful no-chronicle state before writing', async () => {
    await setup({ withChronicle: false });

    const text = fixture.nativeElement.textContent as string;
    expect(text).toContain('Choose a chronicle first');
    expect(fixture.nativeElement.querySelector('textarea[name="text"]')).toBeNull();
    expect(text).toContain('Choose a chronicle first');
  });

  it('shows active chronicle and contributor alias context prominently', async () => {
    await setup();
    comp.alias = 'Nana';
    fixture.detectChanges();

    const context = fixture.nativeElement.querySelector('.capture-context') as HTMLElement;
    expect(context.textContent).toContain('Mila');
    expect(context.textContent).toContain('Nana');
    expect(fixture.nativeElement.querySelector('textarea[name="text"]')).not.toBeNull();
  });

  it('validates alias and memory fields specifically', async () => {
    await setup();

    comp.alias = 'Nana';
    comp.text = '   ';
    await comp.saveMemory();
    expect(comp.textError()).toBe('Write a few words to save this memory.');
    expect(comp.aliasError()).toBeNull();
    expect(comp.statusTone()).toBe('error');
    expect(comp.statusMessage()).toBe('Please fix the highlighted fields.');

    comp.alias = '   ';
    comp.text = 'A memory';
    await comp.saveMemory();
    expect(comp.aliasError()).toBe('Enter a display alias between 1 and 60 characters.');
    expect(comp.textError()).toBeNull();
  });

  it('shows a friendly API error when saving a memory fails without raw details', async () => {
    await setup();
    vi.spyOn(defaultBffClient, 'createMemory').mockRejectedValue(
      new ApiError(503, friendlyMessageForStatus(503), undefined, {
        path: '/api/memories',
        technicalMessage: 'BFF request failed (503): /api/memories',
      }),
    );
    comp.alias = 'Nana';
    comp.text = 'A memory worth keeping';
    await comp.saveMemory();

    expect(comp.statusTone()).toBe('error');
    expect(comp.statusMessage()).toBe(
      'Something went wrong on our end. Please try again in a moment.',
    );
    expect(comp.statusMessage()).not.toMatch(/BFF request failed|503|\/api\/memories/);
    expect(comp.text).toBe('A memory worth keeping');
    expect(comp.alias).toBe('Nana');
  });

  it('saves optional tags and privacy and resets only the saved memory field', async () => {
    await setup();
    const created = {
      id: 'm1',
      chronicleId: 'c1',
      authorName: 'Dev Parent',
      authorAlias: 'Nana',
      authorRelation: 'Family',
      date: '2026-12-20',
      text: 'We flew kites at the beach.',
    };
    const create = vi.spyOn(defaultBffClient, 'createMemory').mockResolvedValue(created);
    fixture.detectChanges();
    const form = ngForm();
    const textarea = fixture.nativeElement.querySelector(
      'textarea[name="text"]',
    ) as HTMLTextAreaElement;
    textarea.value = 'We flew kites at the beach.';
    textarea.dispatchEvent(new Event('input'));
    comp.alias = 'Nana';
    comp.tags = 'beach, family, beach';
    comp.isPrivate = true;
    comp.cadence = 'weekly';
    fixture.detectChanges();
    expect(form.controls['text'].dirty).toBe(true);
    await comp.saveMemory(form);
    fixture.detectChanges();

    expect(create).toHaveBeenCalledWith({
      chronicleId: 'c1',
      contributorId: 'c1',
      alias: 'Nana',
      text: 'We flew kites at the beach.',
      tags: ['beach', 'family'],
      isPrivate: true,
    });
    expect(comp.statusTone()).toBe('success');
    expect(comp.statusMessage()).toBe('Memory saved to chronicle.');
    expect(comp.text).toBe('');
    expect(comp.tags).toBe('');
    expect(comp.isPrivate).toBe(false);
    expect(comp.alias).toBe('Nana');
    expect(comp.cadence).toBe('weekly');
    expect(form.controls['text'].dirty).toBe(false);
    expect(form.controls['text'].touched).toBe(false);
    const resetTextarea = fixture.nativeElement.querySelector(
      'textarea[name="text"]',
    ) as HTMLTextAreaElement;
    expect(resetTextarea.value).toBe('');
    expect(resetTextarea.getAttribute('aria-invalid')).not.toBe('true');
    expect(fixture.nativeElement.querySelector('.field-error')).toBeNull();

    create.mockResolvedValueOnce({ ...created, id: 'm2' });
    comp.text = 'A second memory';
    await comp.saveMemory(form);
    expect(create).toHaveBeenCalledTimes(2);
    expect(comp.statusTone()).toBe('success');
    expect(comp.statusMessage()).toBe('Memory saved to chronicle.');
  });

  it('uploads selected voice and photo media after saving the memory and reports status', async () => {
    await setup();
    const created = {
      id: 'memory-created-1',
      chronicleId: 'c1',
      authorName: 'Dev Parent',
      authorAlias: 'Nana',
      authorRelation: 'Family',
      date: '2026-12-20',
      text: 'Voice note',
    };
    const create = vi.spyOn(defaultBffClient, 'createMemory').mockResolvedValue(created);
    const upload = vi.spyOn(defaultBffClient, 'uploadMedia').mockResolvedValue({
      filename: 'voice.mp3',
      size: 4,
      status: 'queued',
      kind: 'voice',
      content_hash: 'hash',
    });
    const voice = new File([new Uint8Array([0x49, 0x44, 0x33, 0x00])], 'voice.mp3', {
      type: 'audio/mpeg',
    });
    const photo = new File([new Uint8Array([1, 2, 3])], 'photo.png', { type: 'image/png' });
    comp.alias = 'Nana';
    comp.text = '';
    comp.voiceFile.set(voice);
    comp.photoFile.set(photo);

    await comp.saveMemory();
    fixture.detectChanges();

    expect(create).toHaveBeenCalledWith({
      chronicleId: 'c1',
      contributorId: 'c1',
      alias: 'Nana',
      text: 'Voice note',
      tags: undefined,
      isPrivate: undefined,
    });
    expect(upload).toHaveBeenNthCalledWith(1, voice, {
      filename: 'voice.mp3',
      memoryId: 'memory-created-1',
      chronicleId: 'c1',
      contributorId: 'c1',
      kind: 'voice',
    });
    expect(upload).toHaveBeenNthCalledWith(2, photo, {
      filename: 'photo.png',
      memoryId: 'memory-created-1',
      chronicleId: 'c1',
      contributorId: 'c1',
      kind: 'photo',
    });
    expect(comp.statusTone()).toBe('success');
    expect(comp.statusMessage()).toContain('voice note queued for transcription');
    expect(comp.voiceFile()).toBeNull();
    expect(comp.photoFile()).toBeNull();
    expect(comp.text).toBe('');
  });

  it('keeps selected media for retry and reports a friendly upload failure after save', async () => {
    await setup();
    vi.spyOn(defaultBffClient, 'createMemory').mockResolvedValue({
      id: 'memory-2',
      chronicleId: 'c1',
      authorName: 'Dev Parent',
      authorAlias: 'Nana',
      authorRelation: 'Family',
      date: '2026-12-20',
      text: 'A voice memory',
    });
    vi.spyOn(defaultBffClient, 'uploadMedia').mockRejectedValue(new Error('network failed'));
    const voice = new File([new Uint8Array([0x49, 0x44, 0x33])], 'voice.mp3', {
      type: 'audio/mpeg',
    });
    comp.alias = 'Nana';
    comp.text = 'A voice memory';
    comp.voiceFile.set(voice);

    await comp.saveMemory();
    fixture.detectChanges();

    expect(comp.statusTone()).toBe('error');
    expect(comp.statusMessage()).toContain('could not upload the selected media');
    expect(comp.statusMessage()).not.toContain('network failed');
    expect(comp.voiceFile()).toBe(voice);
    expect(comp.text).toBe('A voice memory');
  });

  it('rejects wrong file types before upload', async () => {
    await setup();
    const input = document.createElement('input');
    Object.defineProperty(input, 'files', {
      value: [new File(['not-audio'], 'notes.txt', { type: 'text/plain' })],
    });
    comp.onVoiceSelected({ target: input } as unknown as Event);
    expect(comp.voiceFile()).toBeNull();
    expect(comp.statusTone()).toBe('error');
    expect(comp.statusMessage()).toContain('audio file');
  });

  it('prevents duplicate writes while a save is in progress and allows retry after failure', async () => {
    await setup();
    let rejectSave: (error: unknown) => void = () => undefined;
    const pending = new Promise<never>((_resolve, reject) => {
      rejectSave = reject;
    });
    const create = vi.spyOn(defaultBffClient, 'createMemory').mockReturnValueOnce(pending);
    comp.alias = 'Nana';
    comp.text = 'A retryable memory';

    const first = comp.saveMemory();
    const duplicate = comp.saveMemory();
    expect(create).toHaveBeenCalledTimes(1);
    rejectSave(new Error('network down'));
    await Promise.all([first, duplicate]);
    expect(comp.statusTone()).toBe('error');
    expect(comp.text).toBe('A retryable memory');

    create.mockResolvedValueOnce({
      id: 'm1',
      chronicleId: 'c1',
      authorName: 'Dev Parent',
      authorAlias: 'Nana',
      authorRelation: 'Family',
      date: '2026-12-20',
      text: 'A retryable memory',
    });
    await comp.saveMemory();
    expect(create).toHaveBeenCalledTimes(2);
    expect(comp.statusTone()).toBe('success');
  });

  it('preserves an unfinished draft by identity and chronicle and clears it after confirmed save', async () => {
    await setup();
    comp.updateText('Half-written memory');
    comp.updateAlias('Nana');
    comp.updateTags('park');
    comp.updatePrivate(true);
    const key = memoryDraftKey({ userId: 'capture-user-1', householdId: 'h1', chronicleId: 'c1' });
    expect(key).not.toBeNull();
    expect(sessionStorage.getItem(key as string)).toContain('Half-written memory');

    fixture.destroy();
    const restored = TestBed.createComponent(CaptureComponent);
    fixture = restored;
    comp = fixture.componentInstance;
    fixture.detectChanges();
    expect(comp.text).toBe('Half-written memory');
    expect(comp.alias).toBe('Nana');
    expect(comp.tags).toBe('park');
    expect(comp.isPrivate).toBe(true);

    vi.spyOn(defaultBffClient, 'createMemory').mockResolvedValue({
      id: 'm1',
      chronicleId: 'c1',
      authorName: 'Dev Parent',
      authorAlias: 'Nana',
      authorRelation: 'Family',
      date: '2026-12-20',
      text: 'Half-written memory',
    });
    await comp.saveMemory();
    expect(sessionStorage.getItem(key as string)).toBeNull();
  });

  it('clears a draft when the authenticated session ends', async () => {
    await setup();
    comp.updateText('Private draft');
    const key = memoryDraftKey({
      userId: 'capture-user-1',
      householdId: 'h1',
      chronicleId: 'c1',
    }) as string;
    expect(sessionStorage.getItem(key)).not.toBeNull();

    auth.signOut();
    expect(sessionStorage.getItem(key)).toBeNull();
  });

  it('offers a starter that only fills an empty editor', async () => {
    await setup();
    comp.useStarter();
    expect(comp.text).toContain('A small moment from this week');
    const started = comp.text;
    comp.useStarter();
    expect(comp.text).toBe(started);
  });
});
